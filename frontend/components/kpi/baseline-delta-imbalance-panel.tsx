'use client'

import { useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'
import {
  Activity,
  BarChart3,
  CheckCircle2,
  Euro,
  Gauge,
  GitCompareArrows,
  Leaf,
  Play,
  ShieldCheck,
  Zap,
} from '@/components/ui/solar-icons'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import { useChartTheme } from '@/hooks/use-chart-theme'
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
  EmptyState,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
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
  computeBaselineDelta,
  evaluateScheduleImbalance,
  getEnvironments,
  getScenarios,
  getScenarioStrategies,
  getStrategySimulations,
  runGridLimitComparison,
  type BaselineDeltaResponse,
  type Environment,
  type GridLimitComparisonResponse,
  type ScheduleImbalanceResponse,
  type StrategySimulationRecord,
} from '@/lib/api'

interface LoadedSimulationOption {
  id: number
  label: string
  algorithm: string
  horizonHours: number
  scenarioName: string
  strategyName: string
  status: StrategySimulationRecord['status']
}

const METRIC_LABELS: Record<string, { label: string; unit: string; lowerIsBetter?: boolean }> = {
  total_cost_eur: { label: 'Total Energy Cost', unit: 'EUR', lowerIsBetter: true },
  peak_import_kw: { label: 'Peak Grid Import', unit: 'kW', lowerIsBetter: true },
  total_import_kwh: { label: 'Total Grid Import', unit: 'kWh', lowerIsBetter: true },
  total_export_kwh: { label: 'Total Grid Export', unit: 'kWh' },
  self_sufficiency_pct: { label: 'Self-Sufficiency', unit: '%' },
  self_consumption_pct: { label: 'Self-Consumption', unit: '%' },
  co2_kg: { label: 'CO₂ Emissions', unit: 'kg', lowerIsBetter: true },
}

const DEFAULT_24H_DEMAND = [
  3.2, 2.8, 2.6, 2.5, 2.7, 3.5, 5.2, 7.8,
  8.5, 7.2, 6.4, 5.8, 5.5, 5.6, 6.0, 7.4,
  9.8, 13.5, 15.2, 14.4, 11.8, 8.6, 5.9, 4.1,
]

const DEFAULT_24H_PV_UNIT = [
  0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.05, 0.18,
  0.38, 0.62, 0.82, 0.96, 1.0, 0.95, 0.84, 0.64,
  0.38, 0.16, 0.04, 0.0, 0.0, 0.0, 0.0, 0.0,
]

const DEFAULT_24H_IMPORT_PRICES = [
  0.14, 0.13, 0.12, 0.12, 0.13, 0.16, 0.22, 0.28,
  0.26, 0.21, 0.18, 0.16, 0.15, 0.16, 0.18, 0.24,
  0.32, 0.38, 0.42, 0.39, 0.31, 0.24, 0.19, 0.16,
]

const DEFAULT_24H_EXPORT_PRICES = Array.from({ length: 24 }, () => 0.08)

function formatNumber(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return value.toFixed(digits)
}

function formatSigned(value: number | null | undefined, digits = 2, suffix = ''): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${value.toFixed(digits)}${suffix}`
}

function parseNumberSeries(raw: string): number[] | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const parts = trimmed
    .split(/[,\s]+/)
    .map((part) => part.trim())
    .filter(Boolean)
  const parsed = parts.map(Number)
  if (parsed.length === 0 || parsed.some((v) => !Number.isFinite(v))) {
    return null
  }
  return parsed
}

export function BaselineDeltaImbalancePanel() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  // Shared environment state
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('')
  const [envsLoadedToken, setEnvsLoadedToken] = useState<string | null>(null)
  const loadingEnvs = Boolean(token) && envsLoadedToken !== token
  // The environments or their runs could not be read: nothing may be said about how many runs there are.
  const [loadError, setLoadError] = useState<{ title: string; message: string } | null>(null)

  // P5 Baseline-Delta & Imbalance state
  const [simulations, setSimulations] = useState<LoadedSimulationOption[]>([])
  const [loadedSimEnvKey, setLoadedSimEnvKey] = useState<string | null>(null)
  /** Some simulations could not be read, so the list below is not all of them. */
  const [simsMissing, setSimsMissing] = useState(false)
  const simEnvKey = token && selectedEnvId ? `${token}:${selectedEnvId}` : null
  const loadingSims = Boolean(simEnvKey) && loadedSimEnvKey !== simEnvKey
  const [baselineSimId, setBaselineSimId] = useState<string>('')
  const [candidateSimId, setCandidateSimId] = useState<string>('')
  const [shortPriceEurMwh, setShortPriceEurMwh] = useState('120')
  const [longPriceEurMwh, setLongPriceEurMwh] = useState('40')
  const [committedOverrideInput, setCommittedOverrideInput] = useState('')
  const [computingDelta, setComputingDelta] = useState(false)
  const [deltaError, setDeltaError] = useState<string | null>(null)
  const [deltaResult, setDeltaResult] = useState<BaselineDeltaResponse | null>(null)
  const [standaloneImbalance, setStandaloneImbalance] = useState<ScheduleImbalanceResponse | null>(null)

  // P12 Grid Connection & Zero-Export Tester state
  const [baseGridLimitKw, setBaseGridLimitKw] = useState('25')
  const [eveningCapKw, setEveningCapKw] = useState('10')
  const [eveningStartHour, setEveningStartHour] = useState('17')
  const [eveningEndHour, setEveningEndHour] = useState('20')
  const [pvPeakKw, setPvPeakKw] = useState('22')
  const [batteryKw, setBatteryKw] = useState('8')
  const [batteryKwh, setBatteryKwh] = useState('20')
  const [zeroExportHours, setZeroExportHours] = useState<number[]>([11, 12, 13, 14])
  const [runningGridTest, setRunningGridTest] = useState(false)
  const [gridTestError, setGridTestError] = useState<string | null>(null)
  const [gridTestResult, setGridTestResult] = useState<GridLimitComparisonResponse | null>(null)

  // Load environments on auth
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((envs) => {
        if (cancelled) return
        setEnvironments(envs)
        setLoadError(null)
        setSelectedEnvId((prev) => (prev || envs.length === 0 ? prev : String(envs[0].id)))
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setEnvironments([])
        setLoadError({
          title: 'Unable to load environments',
          message: err instanceof Error ? err.message : 'Failed to load environments',
        })
      })
      .finally(() => {
        if (!cancelled) setEnvsLoadedToken(token)
      })
    return () => {
      cancelled = true
    }
  }, [token])

  // Load completed persisted simulations for the selected environment
  useEffect(() => {
    if (!token || !selectedEnvId || !simEnvKey) return
    const envId = Number(selectedEnvId)
    if (!Number.isInteger(envId) || envId <= 0) return

    let cancelled = false

    async function loadEnvSimulations() {
      try {
        let missing = false
        const none = () => {
          missing = true
          return []
        }
        const scenarios = await getScenarios(token!, envId)
        const scenarioBatches = await Promise.all(
          scenarios.map(async (scenario) => {
            const strategies = await getScenarioStrategies(token!, scenario.id).catch(none)
            const simLists = await Promise.all(
              strategies.map((strat) =>
                getStrategySimulations(token!, strat.id)
                  .catch((): StrategySimulationRecord[] => none())
                  .then((items) => ({ strat, items })),
              ),
            )
            return { scenario, simLists }
          }),
        )

        const loaded: LoadedSimulationOption[] = []
        for (const { scenario, simLists } of scenarioBatches) {
          for (const { strat, items } of simLists) {
            for (const sim of items) {
              if (sim.status !== 'COMPLETED') continue
              const algo = sim.algorithm_used || strat.algorithm || 'unknown'
              loaded.push({
                id: sim.id,
                label: `#${sim.id} · ${algo.toUpperCase()} (${scenario.name} / ${strat.name})`,
                algorithm: algo,
                horizonHours: sim.horizon_hours,
                scenarioName: scenario.name,
                strategyName: strat.name,
                status: sim.status,
              })
            }
          }
        }

        if (cancelled) return
        loaded.sort((a, b) => b.id - a.id)
        setSimulations(loaded)
        setSimsMissing(missing)
        setLoadError(null)
        setDeltaError(null)
        if (loaded.length >= 2) {
          setBaselineSimId(String(loaded[loaded.length - 1].id))
          setCandidateSimId(String(loaded[0].id))
        } else if (loaded.length === 1) {
          setBaselineSimId(String(loaded[0].id))
          setCandidateSimId(String(loaded[0].id))
        } else {
          setBaselineSimId('')
          setCandidateSimId('')
        }
      } catch (err) {
        if (!cancelled) {
          setSimulations([])
          setBaselineSimId('')
          setCandidateSimId('')
          setLoadError({
            title: 'Unable to load simulations',
            message: err instanceof Error ? err.message : 'Failed to load simulations',
          })
        }
      } finally {
        if (!cancelled) setLoadedSimEnvKey(simEnvKey)
      }
    }

    loadEnvSimulations()
    return () => {
      cancelled = true
    }
  }, [token, selectedEnvId, simEnvKey])

  const activeImbalance: ScheduleImbalanceResponse | null =
    deltaResult?.imbalance ?? standaloneImbalance

  async function handleComputeBaselineDelta() {
    if (!token) return
    const bId = Number(baselineSimId)
    const cId = Number(candidateSimId)
    if (!Number.isInteger(bId) || bId <= 0 || !Number.isInteger(cId) || cId <= 0) {
      setDeltaError('Select both a Baseline and a Candidate completed simulation.')
      return
    }
    const shortPrice = Number(shortPriceEurMwh)
    const longPrice = Number(longPriceEurMwh)
    if (!Number.isFinite(shortPrice) || !Number.isFinite(longPrice)) {
      setDeltaError('Imbalance short and long prices must be valid numbers.')
      return
    }

    let committedOverride: number[] | undefined
    if (committedOverrideInput.trim().length > 0) {
      const parsed = parseNumberSeries(committedOverrideInput)
      if (!parsed) {
        setDeltaError('Committed schedule override must be a comma-separated list of numbers.')
        return
      }
      committedOverride = parsed
    }

    setComputingDelta(true)
    setDeltaError(null)
    try {
      const response = await computeBaselineDelta(token, {
        baseline_simulation_id: bId,
        candidate_simulation_id: cId,
        committed_schedule_kw: committedOverride,
        imbalance_short_price_eur_mwh: shortPrice,
        imbalance_long_price_eur_mwh: longPrice,
        timestep_minutes: 60,
      })
      setDeltaResult(response)
      setStandaloneImbalance(null)
    } catch (err) {
      setDeltaError(err instanceof Error ? err.message : 'Failed to compute baseline-delta KPIs')
    } finally {
      setComputingDelta(false)
    }
  }

  async function handleSampleScheduleImbalance() {
    if (!token) return
    const shortPrice = Number(shortPriceEurMwh)
    const longPrice = Number(longPriceEurMwh)
    if (!Number.isFinite(shortPrice) || !Number.isFinite(longPrice)) {
      setDeltaError('Imbalance short and long prices must be valid numbers.')
      return
    }

    const committed = DEFAULT_24H_DEMAND
    const actual = committed.map((val, idx) => {
      if (idx >= 11 && idx <= 14) return Math.max(0, Number((val - 2.4).toFixed(2)))
      if (idx >= 17 && idx <= 20) return Number((val + 1.8).toFixed(2))
      return val
    })

    setComputingDelta(true)
    setDeltaError(null)
    try {
      const response = await evaluateScheduleImbalance(token, {
        committed_schedule_kw: committed,
        actual_net_grid_kw: actual,
        imbalance_short_price_eur_mwh: shortPrice,
        imbalance_long_price_eur_mwh: longPrice,
        timestep_minutes: 60,
      })
      setStandaloneImbalance(response)
    } catch (err) {
      setDeltaError(err instanceof Error ? err.message : 'Failed to evaluate schedule imbalance')
    } finally {
      setComputingDelta(false)
    }
  }

  // Derived 24h import/export cap arrays for P12 preview + solver submission
  const gridProfiles = useMemo(() => {
    const baseLim = Math.max(1, Number(baseGridLimitKw) || 25)
    const capKw = Math.max(0, Number(eveningCapKw) || 10)
    const startH = Math.min(23, Math.max(0, Number(eveningStartHour) || 17))
    const endH = Math.min(23, Math.max(startH, Number(eveningEndHour) || 20))
    const zeroSet = new Set(zeroExportHours)

    const importProfile = Array.from({ length: 24 }, (_, h) =>
      h >= startH && h <= endH ? Math.min(baseLim, capKw) : baseLim,
    )
    const exportProfile = Array.from({ length: 24 }, (_, h) =>
      zeroSet.has(h) ? 0.0 : baseLim,
    )
    return { baseLim, importProfile, exportProfile }
  }, [baseGridLimitKw, eveningCapKw, eveningStartHour, eveningEndHour, zeroExportHours])

  function toggleZeroExportHour(hour: number) {
    setZeroExportHours((prev) =>
      prev.includes(hour) ? prev.filter((h) => h !== hour) : [...prev, hour].sort((a, b) => a - b),
    )
  }

  async function handleRunGridLimitTest() {
    if (!token) return
    const envId = Number(selectedEnvId)
    if (!Number.isInteger(envId) || envId <= 0) {
      setGridTestError('Select an environment before running the grid-limit test.')
      return
    }
    const pvScale = Math.max(0, Number(pvPeakKw) || 22)
    const batPower = Math.max(0, Number(batteryKw) || 0)
    const batEnergy = Math.max(0, Number(batteryKwh) || 0)

    const pvSeries = DEFAULT_24H_PV_UNIT.map((factor) => Number((factor * pvScale).toFixed(2)))

    setRunningGridTest(true)
    setGridTestError(null)
    try {
      const response = await runGridLimitComparison(token, {
        algorithm_names: ['rule_based', 'milp', 'mpc'],
        environment_id: envId,
        horizon_hours: 24,
        pv_forecast_p50: pvSeries,
        demand_forecast: DEFAULT_24H_DEMAND,
        grid_limit_kw: gridProfiles.baseLim,
        grid_import_limit_profile_kw: gridProfiles.importProfile,
        grid_export_limit_profile_kw: gridProfiles.exportProfile,
        zero_export_hours: zeroExportHours,
        import_prices: DEFAULT_24H_IMPORT_PRICES,
        export_prices: DEFAULT_24H_EXPORT_PRICES,
        battery_capacity_kw: batPower > 0 ? batPower : null,
        battery_capacity_kwh: batEnergy > 0 ? batEnergy : null,
        timeout_seconds: 60,
      })
      setGridTestResult(response)
    } catch (err) {
      setGridTestError(
        err instanceof Error ? err.message : 'Failed to run grid connection limit comparison',
      )
    } finally {
      setRunningGridTest(false)
    }
  }

  const imbalanceChartOption = useMemo<EChartsOption>(() => {
    if (!activeImbalance || activeImbalance.intervals.length === 0) {
      return {}
    }
    const labels = activeImbalance.intervals.map((row) => `H${String(row.step).padStart(2, '0')}`)
    const committed = activeImbalance.intervals.map((row) => row.committed_kw)
    const actual = activeImbalance.intervals.map((row) => row.actual_kw)
    const deviations = activeImbalance.intervals.map((row) => ({
      value: row.deviation_kw,
      itemStyle: {
        color: row.deviation_kw > 0 ? chartTheme.danger : chartTheme.success,
      },
    }))

    return {
      tooltip: { trigger: 'axis' },
      legend: {
        data: ['Committed Schedule (kW)', 'Actual Net Grid (kW)', 'Deviation (kW)'],
        bottom: 0,
      },
      grid: { left: 48, right: 48, top: 24, bottom: 48 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'Power (kW)' },
        { type: 'value', name: 'Deviation (kW)' },
      ],
      series: [
        {
          name: 'Committed Schedule (kW)',
          type: 'line',
          data: committed,
          smooth: false,
          lineStyle: { width: 2, type: 'dashed' },
          symbol: 'none',
        },
        {
          name: 'Actual Net Grid (kW)',
          type: 'line',
          data: actual,
          smooth: false,
          lineStyle: { width: 2.5 },
          symbol: 'circle',
          symbolSize: 5,
        },
        {
          name: 'Deviation (kW)',
          type: 'bar',
          yAxisIndex: 1,
          data: deviations,
          barMaxWidth: 16,
          opacity: 0.75,
        },
      ],
    }
  }, [activeImbalance, chartTheme.danger, chartTheme.success])

  const gridProfileChartOption = useMemo<EChartsOption>(() => {
    const labels = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, '0')}:00`)
    return {
      tooltip: { trigger: 'axis' },
      legend: {
        data: ['Import Cap (kW)', 'Export Cap (kW)', 'Reference Demand (kW)'],
        bottom: 0,
      },
      grid: { left: 48, right: 24, top: 24, bottom: 48 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'Power (kW)' },
      series: [
        {
          name: 'Import Cap (kW)',
          type: 'line',
          step: 'end',
          data: gridProfiles.importProfile,
          lineStyle: { width: 2.5 },
          symbol: 'none',
        },
        {
          name: 'Export Cap (kW)',
          type: 'line',
          step: 'end',
          data: gridProfiles.exportProfile,
          lineStyle: { width: 2, type: 'dashed' },
          areaStyle: { opacity: 0.08 },
          symbol: 'none',
        },
        {
          name: 'Reference Demand (kW)',
          type: 'bar',
          data: DEFAULT_24H_DEMAND,
          barMaxWidth: 14,
          itemStyle: { opacity: 0.45 },
        },
      ],
    }
  }, [gridProfiles])

  if (status === 'unauthenticated') {
    return (
      <DashboardPageShell>
        <EmptyState
          icon={<GitCompareArrows className="size-6" />}
          title="Sign in required"
          description="Sign in to compare simulation runs against committed schedules and test grid connection limits."
        />
      </DashboardPageShell>
    )
  }

  return (
    <DashboardPageShell>
      <PageHeader
        size="sm"
        title="Baseline-delta & grid limits"
        description="Compare persisted simulations against committed schedules and verify import caps and zero-export windows."
        actions={
          <div className="w-64">
            <Select
              value={selectedEnvId}
              onValueChange={setSelectedEnvId}
              disabled={loadingEnvs || environments.length === 0}
            >
              <SelectTrigger aria-label="Select environment">
                <SelectValue
                  placeholder={loadingEnvs ? 'Loading environments…' : 'Select environment'}
                />
              </SelectTrigger>
              <SelectContent>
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

      {loadError && (
        <Alert variant="danger">
          <AlertTitle>{loadError.title}</AlertTitle>
          <AlertDescription>{loadError.message}</AlertDescription>
        </Alert>
      )}

      <Tabs defaultValue="baseline-delta" className="space-y-3">
        <TabsList>
          <TabsTrigger value="baseline-delta">
            <GitCompareArrows className="mr-1.5 size-4" aria-hidden="true" />
            Baseline-Delta &amp; Imbalance
          </TabsTrigger>
          <TabsTrigger value="grid-limits">
            <ShieldCheck className="mr-1.5 size-4" aria-hidden="true" />
            Grid Connection &amp; Zero-Export
          </TabsTrigger>
        </TabsList>

        {/* ── TAB 1: BASELINE-DELTA & IMBALANCE ──────────────────────────── */}
        <TabsContent value="baseline-delta" className="space-y-3">
          <Card>
            <CardHeader>
              <CardTitle>Simulation Comparison &amp; BRP Settlement Parameters</CardTitle>
              <CardDescription>
                Pick a Baseline and Candidate simulation from the selected environment, then configure dual-price BRP imbalance settlement rates.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel>Baseline Simulation</FieldLabel>
                  <Select
                    value={baselineSimId}
                    onValueChange={setBaselineSimId}
                    disabled={loadingSims || simulations.length === 0}
                  >
                    <SelectTrigger aria-label="Baseline simulation">
                      <SelectValue
                        placeholder={
                          loadingSims
                            ? 'Loading simulations…'
                            : simulations.length === 0
                              ? loadError || simsMissing ? 'Not available' : 'No completed runs'
                              : 'Select baseline run'
                        }
                      />
                    </SelectTrigger>
                    <SelectContent>
                      {simulations.map((sim) => (
                        <SelectItem key={sim.id} value={String(sim.id)}>
                          {sim.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel>Candidate Simulation</FieldLabel>
                  <Select
                    value={candidateSimId}
                    onValueChange={setCandidateSimId}
                    disabled={loadingSims || simulations.length === 0}
                  >
                    <SelectTrigger aria-label="Candidate simulation">
                      <SelectValue
                        placeholder={
                          loadingSims
                            ? 'Loading simulations…'
                            : simulations.length === 0
                              ? loadError || simsMissing ? 'Not available' : 'No completed runs'
                              : 'Select candidate run'
                        }
                      />
                    </SelectTrigger>
                    <SelectContent>
                      {simulations.map((sim) => (
                        <SelectItem key={sim.id} value={String(sim.id)}>
                          {sim.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="short-price-input">Shortage Price (EUR/MWh)</FieldLabel>
                  <Input
                    id="short-price-input"
                    type="number"
                    step="1"
                    value={shortPriceEurMwh}
                    onChange={(e) => setShortPriceEurMwh(e.target.value)}
                  />
                  <FieldDescription>Paid when actual net load &gt; committed</FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor="long-price-input">Surplus Price (EUR/MWh)</FieldLabel>
                  <Input
                    id="long-price-input"
                    type="number"
                    step="1"
                    value={longPriceEurMwh}
                    onChange={(e) => setLongPriceEurMwh(e.target.value)}
                  />
                  <FieldDescription>Credited when actual net load &lt; committed</FieldDescription>
                </Field>
              </div>

              <Field>
                <FieldLabel htmlFor="committed-override-input">
                  Optional Committed Schedule Override (comma-separated kW)
                </FieldLabel>
                <Input
                  id="committed-override-input"
                  placeholder="Leave blank to use Baseline simulation net grid profile"
                  value={committedOverrideInput}
                  onChange={(e) => setCommittedOverrideInput(e.target.value)}
                />
              </Field>

              {simsMissing && !loadError && (
                <Alert
                  variant="danger"
                  title="Some simulations could not be loaded"
                  description="They are missing from the two lists above. Reload the page to try again."
                />
              )}

              {deltaError && (
                <Alert variant="danger">
                  <AlertTitle>Comparison error</AlertTitle>
                  <AlertDescription>{deltaError}</AlertDescription>
                </Alert>
              )}

              <div className="flex flex-wrap items-center gap-3">
                <Button
                  onClick={handleComputeBaselineDelta}
                  disabled={computingDelta || !baselineSimId || !candidateSimId}
                >
                  <Play className="mr-1.5 size-4" aria-hidden="true" />
                  {computingDelta ? 'Computing…' : 'Compute Baseline-Delta'}
                </Button>
                <Button
                  variant="outline"
                  onClick={handleSampleScheduleImbalance}
                  disabled={computingDelta}
                >
                  <Activity className="mr-1.5 size-4" aria-hidden="true" />
                  Evaluate 24h Sample Schedule Imbalance
                </Button>
                {simulations.length === 0 && !loadingSims && !loadError && !simsMissing && (
                  <Text size="xs" tone="soft">
                    No completed persisted simulations found for this environment yet — you can still run the 24h sample schedule imbalance check.
                  </Text>
                )}
              </div>
            </CardContent>
          </Card>

          {deltaResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Cost Savings vs Baseline"
                      value={formatSigned(deltaResult.summary.cost_savings_eur, 2)}
                      unit="EUR"
                      delta={
                        deltaResult.summary.cost_savings_pct != null
                          ? formatSigned(deltaResult.summary.cost_savings_pct, 1, '%')
                          : undefined
                      }
                      tone={(deltaResult.summary.cost_savings_eur ?? 0) >= 0 ? 'success' : 'danger'}
                      icon={<Euro />}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Peak Import Reduction"
                      value={formatSigned(deltaResult.summary.peak_reduction_kw, 2)}
                      unit="kW"
                      delta={
                        deltaResult.summary.peak_reduction_pct != null
                          ? formatSigned(deltaResult.summary.peak_reduction_pct, 1, '%')
                          : undefined
                      }
                      tone={(deltaResult.summary.peak_reduction_kw ?? 0) >= 0 ? 'success' : 'warning'}
                      icon={<Zap />}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="CO₂ Emissions Reduction"
                      value={formatSigned(deltaResult.summary.co2_reduction_kg, 2)}
                      unit="kg"
                      delta={
                        deltaResult.summary.co2_reduction_pct != null
                          ? formatSigned(deltaResult.summary.co2_reduction_pct, 1, '%')
                          : undefined
                      }
                      tone={(deltaResult.summary.co2_reduction_kg ?? 0) >= 0 ? 'success' : 'danger'}
                      icon={<Leaf />}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Self-Sufficiency Delta"
                      value={formatSigned(deltaResult.summary.self_sufficiency_delta_pp, 2)}
                      unit="pp"
                      sublabel={`Self-consumption ${formatSigned(deltaResult.summary.self_consumption_delta_pp, 2, ' pp')}`}
                      tone={(deltaResult.summary.self_sufficiency_delta_pp ?? 0) >= 0 ? 'brand' : 'warning'}
                      icon={<Gauge />}
                    />
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Metric-by-Metric Baseline-Delta Table</CardTitle>
                  <CardDescription>
                    Baseline Run #{deltaResult.baseline_simulation_id} ({deltaResult.baseline_algorithm ?? 'unknown'}) vs Candidate Run #{deltaResult.candidate_simulation_id} ({deltaResult.candidate_algorithm ?? 'unknown'})
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Metric</TableHead>
                        <TableHead className="text-right">Baseline</TableHead>
                        <TableHead className="text-right">Candidate</TableHead>
                        <TableHead className="text-right">Delta (Abs)</TableHead>
                        <TableHead className="text-right">Delta (%)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {Object.entries(deltaResult.metrics).map(([key, item]) => {
                        const meta = METRIC_LABELS[key] ?? { label: key, unit: '' }
                        return (
                          <TableRow key={key}>
                            <TableCell className="font-medium">
                              {meta.label}{' '}
                              {meta.unit && (
                                <Text as="span" size="xs" tone="soft">
                                  ({meta.unit})
                                </Text>
                              )}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatNumber(item.baseline)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatNumber(item.candidate)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatSigned(item.delta_abs)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {item.delta_pct != null ? formatSigned(item.delta_pct, 2, '%') : '—'}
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

          {activeImbalance && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Schedule Adherence"
                      value={formatNumber(activeImbalance.schedule_adherence_pct, 1)}
                      unit="%"
                      sublabel={`Max |dev| ${formatNumber(activeImbalance.max_abs_deviation_kw, 2)} kW`}
                      tone={activeImbalance.schedule_adherence_pct >= 90 ? 'success' : 'warning'}
                      icon={<CheckCircle2 />}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Short / Positive Imbalance"
                      value={formatNumber(activeImbalance.positive_imbalance_kwh, 2)}
                      unit="kWh"
                      sublabel={`Cost ${formatNumber(activeImbalance.imbalance_cost_eur, 2)} EUR`}
                      tone="danger"
                      icon={<Activity />}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Long / Negative Imbalance"
                      value={formatNumber(activeImbalance.negative_imbalance_kwh, 2)}
                      unit="kWh"
                      sublabel={`Credit ${formatNumber(activeImbalance.imbalance_revenue_eur, 2)} EUR`}
                      tone="blue"
                      icon={<BarChart3 />}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Net Imbalance Settlement"
                      value={formatNumber(activeImbalance.net_imbalance_settlement_eur, 2)}
                      unit="EUR"
                      sublabel={`Total vol. ${formatNumber(activeImbalance.total_imbalance_volume_kwh, 2)} kWh`}
                      tone={activeImbalance.net_imbalance_settlement_eur <= 0 ? 'success' : 'warning'}
                      icon={<Euro />}
                    />
                  </CardContent>
                </Card>
              </div>

              <ChartCard
                title="Committed Schedule vs Actual Net Grid Profile"
                description="Per-interval net grid exchange (kW) with shortage (red) and surplus (green) deviation bars."
                height={340}
              >
                <EChartsBase option={imbalanceChartOption} height={340} />
              </ChartCard>
            </>
          )}
        </TabsContent>

        {/* ── TAB 2: GRID CONNECTION & ZERO-EXPORT TESTER (P12) ──────────── */}
        <TabsContent value="grid-limits" className="space-y-6">
          <Card>
            <CardHeader>
              <CardTitle>Time-Varying Grid Connection &amp; Zero-Export Profile</CardTitle>
              <CardDescription>
                Configure a 24-hour DSO import congestion window and zero-export PV feed-in hours, then compare MILP, MPC, and Rule-Based compliance live.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel htmlFor="base-grid-limit">Base Connection Limit (kW)</FieldLabel>
                  <Input
                    id="base-grid-limit"
                    type="number"
                    min="1"
                    value={baseGridLimitKw}
                    onChange={(e) => setBaseGridLimitKw(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="evening-cap">Congestion Import Cap (kW)</FieldLabel>
                  <Input
                    id="evening-cap"
                    type="number"
                    min="0"
                    value={eveningCapKw}
                    onChange={(e) => setEveningCapKw(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="evening-start">Congestion Window Start (h)</FieldLabel>
                  <Input
                    id="evening-start"
                    type="number"
                    min="0"
                    max="23"
                    value={eveningStartHour}
                    onChange={(e) => setEveningStartHour(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="evening-end">Congestion Window End (h)</FieldLabel>
                  <Input
                    id="evening-end"
                    type="number"
                    min="0"
                    max="23"
                    value={eveningEndHour}
                    onChange={(e) => setEveningEndHour(e.target.value)}
                  />
                </Field>
              </div>

              <div className="grid gap-4 sm:grid-cols-3">
                <Field>
                  <FieldLabel htmlFor="pv-peak-kw">PV Peak Output (kW)</FieldLabel>
                  <Input
                    id="pv-peak-kw"
                    type="number"
                    min="0"
                    value={pvPeakKw}
                    onChange={(e) => setPvPeakKw(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="bat-power-kw">Battery Power (kW)</FieldLabel>
                  <Input
                    id="bat-power-kw"
                    type="number"
                    min="0"
                    value={batteryKw}
                    onChange={(e) => setBatteryKw(e.target.value)}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="bat-energy-kwh">Battery Capacity (kWh)</FieldLabel>
                  <Input
                    id="bat-energy-kwh"
                    type="number"
                    min="0"
                    value={batteryKwh}
                    onChange={(e) => setBatteryKwh(e.target.value)}
                  />
                </Field>
              </div>

              <div className="space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Text size="sm" weight="medium">
                    Zero-Export Hours (0.0 kW Export Cap) — {zeroExportHours.length} selected
                  </Text>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setZeroExportHours([11, 12, 13, 14])}
                    >
                      Midday (11–14)
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setZeroExportHours(Array.from({ length: 24 }, (_, i) => i))}
                    >
                      Full Day (0–23)
                    </Button>
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => setZeroExportHours([])}
                    >
                      Clear
                    </Button>
                  </div>
                </div>
                <div className="grid grid-cols-6 gap-1.5 sm:grid-cols-12">
                  {Array.from({ length: 24 }, (_, hour) => {
                    const active = zeroExportHours.includes(hour)
                    return (
                      <Button
                        key={hour}
                        size="sm"
                        variant={active ? 'default' : 'outline'}
                        onClick={() => toggleZeroExportHour(hour)}
                        aria-pressed={active}
                        className="tabular-nums"
                      >
                        {String(hour).padStart(2, '0')}h
                      </Button>
                    )
                  })}
                </div>
              </div>

              {gridTestError && (
                <Alert variant="danger">
                  <AlertTitle>Optimization test error</AlertTitle>
                  <AlertDescription>{gridTestError}</AlertDescription>
                </Alert>
              )}

              <Button
                onClick={handleRunGridLimitTest}
                disabled={runningGridTest || !selectedEnvId}
              >
                <Play className="mr-1.5 size-4" aria-hidden="true" />
                {runningGridTest
                  ? 'Running MILP / MPC / Rule-Based…'
                  : 'Run Grid-Limit Optimization Comparison'}
              </Button>
            </CardContent>
          </Card>

          <ChartCard
            title="Configured 24h Grid Import / Export Limit Envelope"
            description="Step-profile showing DSO import congestion cap and zero-export windows against reference load."
            height={280}
          >
            <EChartsBase option={gridProfileChartOption} height={280} />
          </ChartCard>

          {gridTestResult && (
            <Card>
              <CardHeader>
                <CardTitle>Zero-Export Compliance &amp; Grid Utilization Results</CardTitle>
                <CardDescription>
                  Ranked by total operating cost (EUR) across {gridTestResult.problem_summary.horizon_hours}h horizon.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Algorithm</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead className="text-right">Cost (EUR)</TableHead>
                      <TableHead className="text-right">Import (kWh)</TableHead>
                      <TableHead className="text-right">Export (kWh)</TableHead>
                      <TableHead className="text-right">Max Import Util (%)</TableHead>
                      <TableHead className="text-right">Zero-Export Steps</TableHead>
                      <TableHead className="text-right">Curtailed PV (kWh)</TableHead>
                      <TableHead className="text-right">Limit Breaches</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {gridTestResult.algorithms.map((algo) => {
                      const breaches = algo.grid_limit_breach_steps ?? 0
                      return (
                        <TableRow key={algo.name}>
                          <TableCell className="font-medium uppercase">{algo.name}</TableCell>
                          <TableCell>
                            <Badge status={algo.status === 'optimal' ? 'completed' : 'warning'} size="sm">
                              {algo.status}
                            </Badge>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(algo.cost_eur, 2)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(algo.grid_import_kwh, 2)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(algo.grid_export_kwh, 2)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(algo.max_import_utilization_pct, 1)}%
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {algo.zero_export_window_steps ?? 0}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(algo.curtailed_during_zero_export_kwh, 2)}
                          </TableCell>
                          <TableCell className="text-right">
                            <Badge
                              status={breaches === 0 ? 'completed' : 'failed'}
                              size="sm"
                            >
                              {breaches === 0 ? '0 (Compliant)' : `${breaches} breach`}
                            </Badge>
                          </TableCell>
                        </TableRow>
                      )
                    })}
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
