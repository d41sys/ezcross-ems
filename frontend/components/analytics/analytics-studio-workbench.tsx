'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import {
  Activity,
  BatteryCharging,
  CheckCircle2,
  Grid3x3,
  Leaf,
  LineChart,
  Play,
  Thermometer,
  Zap,
} from '@/components/ui/solar-icons'

import {
  buildBatteryDegradationPreset,
  buildBatterySohChartOption,
  buildCapacitySweepHeatmapOption,
  buildCapacitySweepPreset,
  buildCarbonChartOption,
  buildCarbonPreset,
  buildConformalFanChartOption,
  buildConformalPricePreset,
  buildIpmvpCusumChartOption,
  buildIpmvpPreset,
  buildOpenAdrDrChartOption,
  buildOpenAdrDrPreset,
  buildRainflowHistogramOption,
  type SweepHeatmapMetric,
} from '@/components/analytics/analytics-presets'
import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import { showOnlySamples } from '@/components/layout/environments-failed'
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
import {
  getLibrarySimulations,
  type SimulationRunLibraryRead,
} from '@/lib/api/library'
import {
  getAnalyticsCatalog,
  runBatteryDegradation,
  runCapacitySweep,
  runCarbonAccounting,
  runConformalPriceForecast,
  runIpmvpMv,
  runOpenAdrDrEvent,
  type BatteryChemistry,
  type BatteryDegradationResponse,
  type CapacitySweepResponse,
  type CarbonAccountingResponse,
  type CarbonCountry,
  type ConformalMethod,
  type ConformalMode,
  type ConformalPriceForecastResponse,
  type IpmvpGranularity,
  type IpmvpModelType,
  type IpmvpMvResponse,
  type OpenAdrDrResponse,
} from '@/lib/api/research-analytics'
import { useWorkspaceStore } from '@/stores/workspace-store'

type AnalyticsTabId = 'carbon' | 'degradation' | 'sweep' | 'conformal' | 'ipmvp' | 'dr'

const SYNTHETIC_SIM_VALUE = 'synthetic'
const DEFAULT_DEGRADATION_LIFE_YEARS = 15

function fmt(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function parseNum(raw: string, fallback: number): number {
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : fallback
}

function errorMessage(err: unknown): string {
  return err instanceof Error ? err.message : 'Analytics request failed'
}

export function AnalyticsStudioWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const activeWorkspaceId = useWorkspaceStore((state) => state.activeWorkspaceId)
  const workspacesSynced = useWorkspaceStore((state) => state.synced)

  const [activeTab, setActiveTab] = useState<AnalyticsTabId>('carbon')
  const [simulations, setSimulations] = useState<SimulationRunLibraryRead[]>([])

  // ── P11 Carbon State ───────────────────────────────────────────────────────
  const [carbonCountry, setCarbonCountry] = useState<CarbonCountry>('NL')
  const [carbonSimId, setCarbonSimId] = useState<string>(SYNTHETIC_SIM_VALUE)
  const [carbonGcSharePct, setCarbonGcSharePct] = useState<number>(35)
  const [carbonIntensityScale, setCarbonIntensityScale] = useState<number>(1.0)
  const [carbonResult, setCarbonResult] = useState<CarbonAccountingResponse | null>(null)
  const [carbonLoading, setCarbonLoading] = useState(false)
  const [carbonError, setCarbonError] = useState<string | null>(null)

  // ── P13 Battery Degradation State ──────────────────────────────────────────
  const [degChemistry, setDegChemistry] = useState<BatteryChemistry>('LFP')
  const [degSimId, setDegSimId] = useState<string>(SYNTHETIC_SIM_VALUE)
  const [degCapacityKwh, setDegCapacityKwh] = useState<number>(120)
  const [degTempC, setDegTempC] = useState<number>(25)
  const [degCapexPerKwh, setDegCapexPerKwh] = useState<number>(300)
  const [degResult, setDegResult] = useState<BatteryDegradationResponse | null>(null)
  const [degLoading, setDegLoading] = useState(false)
  const [degError, setDegError] = useState<string | null>(null)

  // ── P15 Capacity Sweep State ───────────────────────────────────────────────
  const [sweepPvMin, setSweepPvMin] = useState<number>(0)
  const [sweepPvMax, setSweepPvMax] = useState<number>(120)
  const [sweepPvSteps, setSweepPvSteps] = useState<number>(5)
  const [sweepBessMin, setSweepBessMin] = useState<number>(0)
  const [sweepBessMax, setSweepBessMax] = useState<number>(160)
  const [sweepBessSteps, setSweepBessSteps] = useState<number>(5)
  const [sweepImportTariff, setSweepImportTariff] = useState<number>(0.29)
  const [sweepExportTariff, setSweepExportTariff] = useState<number>(0.07)
  const [sweepDemandCharge, setSweepDemandCharge] = useState<number>(40)
  const [sweepMetric, setSweepMetric] = useState<SweepHeatmapMetric>('annualized_total_cost_eur')
  const [sweepResult, setSweepResult] = useState<CapacitySweepResponse | null>(null)
  const [sweepLoading, setSweepLoading] = useState(false)
  const [sweepError, setSweepError] = useState<string | null>(null)

  // ── P16 Conformal Price Forecast State ─────────────────────────────────────
  const [confMethod, setConfMethod] = useState<ConformalMethod>('split')
  const [confMode, setConfMode] = useState<ConformalMode>('symmetric')
  const [confAlpha, setConfAlpha] = useState<number>(0.1)
  const [confBessKwh, setConfBessKwh] = useState<number>(100)
  const [confBessKw, setConfBessKw] = useState<number>(50)
  const [confActuals, setConfActuals] = useState<number[]>([])
  const [confResult, setConfResult] = useState<ConformalPriceForecastResponse | null>(null)
  const [confLoading, setConfLoading] = useState(false)
  const [confError, setConfError] = useState<string | null>(null)

  // ── P17 IPMVP M&V State ────────────────────────────────────────────────────
  const [mvModelType, setMvModelType] = useState<IpmvpModelType>('3P_H')
  const [mvGranularity, setMvGranularity] = useState<IpmvpGranularity>('monthly')
  const [mvFloorArea, setMvFloorArea] = useState<number>(2500)
  const [mvSavingsTargetPct, setMvSavingsTargetPct] = useState<number>(18)
  const [mvResult, setMvResult] = useState<IpmvpMvResponse | null>(null)
  const [mvLoading, setMvLoading] = useState(false)
  const [mvError, setMvError] = useState<string | null>(null)

  // ── P19 OpenADR 3.0 DR State ───────────────────────────────────────────────
  const [drStartStep, setDrStartStep] = useState<number>(8)
  const [drEndStep, setDrEndStep] = useState<number>(12)
  const [drCommittedKw, setDrCommittedKw] = useState<number>(35)
  const [drEnergyPayment, setDrEnergyPayment] = useState<number>(0.85)
  const [drXDays, setDrXDays] = useState<number>(4)
  const [drYDays, setDrYDays] = useState<number>(5)
  const [drUseAdjustedCbl, setDrUseAdjustedCbl] = useState<boolean>(true)
  const [drMeteredLoad, setDrMeteredLoad] = useState<number[]>([])
  const [drResult, setDrResult] = useState<OpenAdrDrResponse | null>(null)
  const [drLoading, setDrLoading] = useState(false)
  const [drError, setDrError] = useState<string | null>(null)

  // Load catalog and persisted simulations once session is available
  useEffect(() => {
    if (!token) return
    let mounted = true
    void (async () => {
      try {
        await getAnalyticsCatalog({ token })
      } catch {
        // Non-blocking metadata warm-up
      }
    })()

    if (activeWorkspaceId && workspacesSynced) {
      void (async () => {
        try {
          const sims = await getLibrarySimulations(token, activeWorkspaceId)
          if (mounted) {
            setSimulations(sims.filter((s) => s.status.toUpperCase() === 'COMPLETED'))
          }
        } catch {
          if (mounted) {
            setSimulations([])
            showOnlySamples('simulations')
          }
        }
      })()
    }
    return () => {
      mounted = false
    }
  }, [token, activeWorkspaceId, workspacesSynced])

  // ── Execution Handlers ─────────────────────────────────────────────────────

  const executeCarbon = useCallback(async () => {
    if (!token) return
    setCarbonLoading(true)
    setCarbonError(null)
    try {
      const simId = carbonSimId === SYNTHETIC_SIM_VALUE ? null : Number(carbonSimId)
      const payload = buildCarbonPreset({
        country: carbonCountry,
        simulationId: Number.isFinite(simId) ? simId : null,
        contractedGcSharePct: carbonGcSharePct,
        gridIntensityScale: carbonIntensityScale,
      })
      const res = await runCarbonAccounting(payload, { token })
      setCarbonResult(res)
    } catch (err) {
      setCarbonError(errorMessage(err))
    } finally {
      setCarbonLoading(false)
    }
  }, [token, carbonCountry, carbonSimId, carbonGcSharePct, carbonIntensityScale])

  const executeDegradation = useCallback(async () => {
    if (!token) return
    setDegLoading(true)
    setDegError(null)
    try {
      const simId = degSimId === SYNTHETIC_SIM_VALUE ? null : Number(degSimId)
      const payload = buildBatteryDegradationPreset({
        chemistry: degChemistry,
        simulationId: Number.isFinite(simId) ? simId : null,
        capacityKwh: degCapacityKwh,
        ambientTempC: degTempC,
        capexEurPerKwh: degCapexPerKwh,
        projectLifeYears: DEFAULT_DEGRADATION_LIFE_YEARS,
      })
      const res = await runBatteryDegradation(payload, { token })
      setDegResult(res)
    } catch (err) {
      setDegError(errorMessage(err))
    } finally {
      setDegLoading(false)
    }
  }, [token, degChemistry, degSimId, degCapacityKwh, degTempC, degCapexPerKwh])

  const executeCapacitySweep = useCallback(async () => {
    if (!token) return
    setSweepLoading(true)
    setSweepError(null)
    try {
      const payload = buildCapacitySweepPreset({
        pvMinKwp: sweepPvMin,
        pvMaxKwp: sweepPvMax,
        pvSteps: sweepPvSteps,
        bessMinKwh: sweepBessMin,
        bessMaxKwh: sweepBessMax,
        bessSteps: sweepBessSteps,
        importTariff: sweepImportTariff,
        exportTariff: sweepExportTariff,
        demandCharge: sweepDemandCharge,
      })
      const res = await runCapacitySweep(payload, { token })
      setSweepResult(res)
    } catch (err) {
      setSweepError(errorMessage(err))
    } finally {
      setSweepLoading(false)
    }
  }, [
    token,
    sweepPvMin,
    sweepPvMax,
    sweepPvSteps,
    sweepBessMin,
    sweepBessMax,
    sweepBessSteps,
    sweepImportTariff,
    sweepExportTariff,
    sweepDemandCharge,
  ])

  const executeConformal = useCallback(async () => {
    if (!token) return
    setConfLoading(true)
    setConfError(null)
    try {
      const { request, actualSeries } = buildConformalPricePreset({
        method: confMethod,
        mode: confMode,
        alpha: confAlpha,
        bessCapacityKwh: confBessKwh,
        bessPowerKw: confBessKw,
      })
      const res = await runConformalPriceForecast(request, { token })
      setConfActuals(actualSeries)
      setConfResult(res)
    } catch (err) {
      setConfError(errorMessage(err))
    } finally {
      setConfLoading(false)
    }
  }, [token, confMethod, confMode, confAlpha, confBessKwh, confBessKw])

  const executeIpmvp = useCallback(async () => {
    if (!token) return
    setMvLoading(true)
    setMvError(null)
    try {
      const payload = buildIpmvpPreset({
        modelType: mvModelType,
        granularity: mvGranularity,
        floorAreaM2: mvFloorArea,
        savingsTargetPct: mvSavingsTargetPct,
      })
      const res = await runIpmvpMv(payload, { token })
      setMvResult(res)
    } catch (err) {
      setMvError(errorMessage(err))
    } finally {
      setMvLoading(false)
    }
  }, [token, mvModelType, mvGranularity, mvFloorArea, mvSavingsTargetPct])

  const executeOpenAdrDr = useCallback(async () => {
    if (!token) return
    setDrLoading(true)
    setDrError(null)
    try {
      const payload = buildOpenAdrDrPreset({
        eventStartStep: drStartStep,
        eventEndStep: drEndStep,
        committedReductionKw: drCommittedKw,
        energyPaymentEurPerKwh: drEnergyPayment,
        xDays: drXDays,
        yDays: drYDays,
        useAdjustedCbl: drUseAdjustedCbl,
      })
      const res = await runOpenAdrDrEvent(payload, { token })
      setDrMeteredLoad(payload.metered_load_kw)
      setDrResult(res)
    } catch (err) {
      setDrError(errorMessage(err))
    } finally {
      setDrLoading(false)
    }
  }, [
    token,
    drStartStep,
    drEndStep,
    drCommittedKw,
    drEnergyPayment,
    drXDays,
    drYDays,
    drUseAdjustedCbl,
  ])

  // Run initial Carbon audit once authenticated (without synchronous setState in effect)
  useEffect(() => {
    if (!token) return
    let mounted = true
    void (async () => {
      try {
        const payload = buildCarbonPreset({
          country: 'NL',
          simulationId: null,
          contractedGcSharePct: 35,
          gridIntensityScale: 1.0,
        })
        const res = await runCarbonAccounting(payload, { token })
        if (mounted) {
          setCarbonResult((prev) => prev ?? res)
        }
      } catch (err) {
        if (mounted) {
          setCarbonError((prev) => prev ?? errorMessage(err))
        }
      }
    })()
    return () => {
      mounted = false
    }
  }, [token])

  const handleTabChange = useCallback(
    (next: string) => {
      const tab = next as AnalyticsTabId
      setActiveTab(tab)
      if (!token) return
      if (tab === 'carbon' && !carbonResult && !carbonLoading) {
        void executeCarbon()
      } else if (tab === 'degradation' && !degResult && !degLoading) {
        void executeDegradation()
      } else if (tab === 'sweep' && !sweepResult && !sweepLoading) {
        void executeCapacitySweep()
      } else if (tab === 'conformal' && !confResult && !confLoading) {
        void executeConformal()
      } else if (tab === 'ipmvp' && !mvResult && !mvLoading) {
        void executeIpmvp()
      } else if (tab === 'dr' && !drResult && !drLoading) {
        void executeOpenAdrDr()
      }
    },
    [
      token,
      carbonResult,
      carbonLoading,
      executeCarbon,
      degResult,
      degLoading,
      executeDegradation,
      sweepResult,
      sweepLoading,
      executeCapacitySweep,
      confResult,
      confLoading,
      executeConformal,
      mvResult,
      mvLoading,
      executeIpmvp,
      drResult,
      drLoading,
      executeOpenAdrDr,
    ],
  )

  // ── Memoized Chart Options ─────────────────────────────────────────────────

  const carbonChartOption = useMemo(
    () => (carbonResult ? buildCarbonChartOption(carbonResult) : null),
    [carbonResult],
  )
  const sohChartOption = useMemo(
    () => (degResult ? buildBatterySohChartOption(degResult) : null),
    [degResult],
  )
  const rainflowChartOption = useMemo(
    () => (degResult ? buildRainflowHistogramOption(degResult) : null),
    [degResult],
  )
  const sweepHeatmapOption = useMemo(
    () => (sweepResult ? buildCapacitySweepHeatmapOption(sweepResult, sweepMetric) : null),
    [sweepResult, sweepMetric],
  )
  const conformalChartOption = useMemo(
    () => (confResult ? buildConformalFanChartOption(confResult, confActuals) : null),
    [confResult, confActuals],
  )
  const ipmvpChartOption = useMemo(
    () => (mvResult ? buildIpmvpCusumChartOption(mvResult) : null),
    [mvResult],
  )
  const drChartOption = useMemo(
    () => (drResult ? buildOpenAdrDrChartOption(drResult, drMeteredLoad) : null),
    [drResult, drMeteredLoad],
  )

  return (
    <DashboardPageShell>
      <Tabs
        value={activeTab}
        onValueChange={handleTabChange}
        className="flex flex-col gap-3"
      >
        <section
          data-slot="page-header-card"
          className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none"
        >
          <PageHeader
            size="sm"
            title="Analytics workbench"
            description="Evaluate carbon accounting, battery degradation, capacity sweeps, price forecasts, and DR settlement."
          />
          <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
            <TabsList>
              <TabsTrigger value="carbon">
                <Leaf className="mr-1.5 size-3.5" aria-hidden="true" />
                Carbon
              </TabsTrigger>
              <TabsTrigger value="degradation">
                <BatteryCharging className="mr-1.5 size-3.5" aria-hidden="true" />
                Battery Degradation
              </TabsTrigger>
              <TabsTrigger value="sweep">
                <Grid3x3 className="mr-1.5 size-3.5" aria-hidden="true" />
                Capacity Sweep
              </TabsTrigger>
              <TabsTrigger value="conformal">
                <LineChart className="mr-1.5 size-3.5" aria-hidden="true" />
                Price Forecasting
              </TabsTrigger>
              <TabsTrigger value="ipmvp">
                <Thermometer className="mr-1.5 size-3.5" aria-hidden="true" />
                Weather M&amp;V
              </TabsTrigger>
              <TabsTrigger value="dr">
                <Zap className="mr-1.5 size-3.5" aria-hidden="true" />
                DR Simulator
              </TabsTrigger>
            </TabsList>
          </div>
        </section>

        {/* ── TAB 1: Carbon Accounting ──────────────────────────────────── */}
        <TabsContent value="carbon" className="mt-0 flex flex-col gap-3">
          <Card>
            <CardHeader>
              <CardTitle>Time-Resolved Carbon Accounting</CardTitle>
              <CardDescription>
                GHG Protocol Scope 2 Dual Reporting (Location vs Market), EnergyTag 24/7 CFE hourly matching, and consequential MEF delta.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel>Grid Jurisdiction</FieldLabel>
                <Select
                  value={carbonCountry}
                  onValueChange={(val) => setCarbonCountry(val as CarbonCountry)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="NL">Netherlands (NL)</SelectItem>
                    <SelectItem value="SE">Sweden (SE)</SelectItem>
                    <SelectItem value="BE">Belgium (BE)</SelectItem>
                    <SelectItem value="DE">Germany (DE)</SelectItem>
                    <SelectItem value="EU">EU-27 Average (EU)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>Dispatch Source</FieldLabel>
                <Select value={carbonSimId} onValueChange={setCarbonSimId}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={SYNTHETIC_SIM_VALUE}>Sample 24h District Profile</SelectItem>
                    {simulations.map((sim) => (
                      <SelectItem key={sim.id} value={String(sim.id)}>
                        Sim #{sim.id} — {sim.environment_name} ({sim.algorithm})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>Contracted GoO / GC Share (%)</FieldLabel>
                <Input
                  type="number"
                  min={0}
                  max={100}
                  value={carbonGcSharePct}
                  onChange={(e) => setCarbonGcSharePct(parseNum(e.target.value, 35))}
                  disabled={carbonSimId !== SYNTHETIC_SIM_VALUE}
                />
              </Field>

              <Field>
                <FieldLabel>Grid Intensity Multiplier</FieldLabel>
                <Input
                  type="number"
                  step={0.1}
                  min={0.1}
                  max={3}
                  value={carbonIntensityScale}
                  onChange={(e) => setCarbonIntensityScale(parseNum(e.target.value, 1.0))}
                  disabled={carbonSimId !== SYNTHETIC_SIM_VALUE}
                />
              </Field>

              <div className="flex items-end justify-start">
                <Button onClick={() => void executeCarbon()} disabled={carbonLoading || !token}>
                  <Play className="mr-1.5 size-3.5" aria-hidden="true" />
                  {carbonLoading ? 'Computing…' : 'Run Carbon Audit'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {carbonError && <Alert variant="danger" title="Carbon audit failed" description={carbonError} />}

          {carbonResult && (
            <>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardStat
                    label="Scope 2 Location (Controlled)"
                    value={fmt(carbonResult.scope2_dual_reporting.controlled.location_based.emissions_kg)}
                    unit="kg CO₂"
                    sublabel={`Avoided ${fmt(carbonResult.scope2_dual_reporting.location_based_avoided_kg)} kg`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Scope 2 Market (Controlled)"
                    value={fmt(carbonResult.scope2_dual_reporting.controlled.market_based.emissions_kg)}
                    unit="kg CO₂"
                    sublabel={`Avoided ${fmt(carbonResult.scope2_dual_reporting.market_based_avoided_kg)} kg`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="24/7 CFE Hourly Score"
                    value={fmt(carbonResult.cfe_247_matching.controlled.cfe_247_pct)}
                    unit="%"
                    tone="success"
                    sublabel={`+${fmt(carbonResult.cfe_247_matching.cfe_247_uplift_pct_points)} pp vs baseline`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Consequential MEF Avoided"
                    value={fmt(carbonResult.consequential_mef.avoided_emissions_kg)}
                    unit="kg CO₂"
                    tone="brand"
                    sublabel={
                      carbonResult.reconciliation.all_balances_reconciled
                        ? 'Balances reconciled'
                        : 'Check reconciliation'
                    }
                  />
                </Card>
              </div>

              <ChartCard
                title="Scope 2 Dual Reporting vs Consequential Marginal Emissions"
                description={carbonResult.reconciliation.separation_notice}
                height={320}
                loading={carbonLoading}
              >
                {carbonChartOption && <EChartsBase option={carbonChartOption} height={320} />}
              </ChartCard>
            </>
          )}
        </TabsContent>

        {/* ── TAB 2: P13 Battery Degradation ─────────────────────────────── */}
        <TabsContent value="degradation" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>Battery Degradation &amp; LCOS Wear Cost</CardTitle>
              <CardDescription>
                ASTM E1049-85 4-point rainflow cycle counting, Arrhenius thermal aging, Miner cumulative fade, and discounted LCOS.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6">
              <Field>
                <FieldLabel>Cell Chemistry</FieldLabel>
                <Select
                  value={degChemistry}
                  onValueChange={(val) => setDegChemistry(val as BatteryChemistry)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="LFP">LFP (LiFePO₄)</SelectItem>
                    <SelectItem value="NMC">NMC (NiMnCo)</SelectItem>
                    <SelectItem value="NCA">NCA (NiCoAl)</SelectItem>
                    <SelectItem value="LTO">LTO (Titanate)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>SoC Profile Source</FieldLabel>
                <Select value={degSimId} onValueChange={setDegSimId}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={SYNTHETIC_SIM_VALUE}>Synthetic 7-Day Cycling</SelectItem>
                    {simulations.map((sim) => (
                      <SelectItem key={sim.id} value={String(sim.id)}>
                        Sim #{sim.id} — {sim.environment_name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>Capacity (kWh)</FieldLabel>
                <Input
                  type="number"
                  min={1}
                  value={degCapacityKwh}
                  onChange={(e) => setDegCapacityKwh(parseNum(e.target.value, 120))}
                />
              </Field>

              <Field>
                <FieldLabel>Ambient Temp (°C)</FieldLabel>
                <Input
                  type="number"
                  min={-20}
                  max={65}
                  value={degTempC}
                  onChange={(e) => setDegTempC(parseNum(e.target.value, 25))}
                />
              </Field>

              <Field>
                <FieldLabel>CAPEX (€/kWh)</FieldLabel>
                <Input
                  type="number"
                  min={50}
                  value={degCapexPerKwh}
                  onChange={(e) => setDegCapexPerKwh(parseNum(e.target.value, 300))}
                />
              </Field>

              <div className="flex items-end">
                <Button onClick={() => void executeDegradation()} disabled={degLoading || !token} className="w-full">
                  <Play className="mr-1.5 size-3.5" aria-hidden="true" />
                  {degLoading ? 'Computing…' : 'Run Rainflow'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {degError && <Alert variant="danger" title="Battery degradation failed" description={degError} />}

          {degResult && (
            <>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
                <Card>
                  <CardStat
                    label="Equivalent Full Cycles"
                    value={fmt(degResult.summary.equivalent_full_cycles, 2)}
                    unit="EFC"
                    sublabel={`${degResult.rainflow.full_cycle_count} full · ${degResult.rainflow.half_cycle_count} half`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Horizon SoH Fade"
                    value={fmt(degResult.summary.total_fade * 100, 3)}
                    unit="%"
                    sublabel={`Final SoH ${fmt(degResult.summary.final_soh * 100, 2)}%`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Marginal Wear Cost"
                    value={fmt(degResult.summary.marginal_wear_cost_eur_per_mwh, 2)}
                    unit="€/MWh"
                    tone="warning"
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Discounted LCOS"
                    value={fmt(degResult.summary.lcos_eur_per_mwh, 1)}
                    unit="€/MWh"
                    tone="brand"
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Projected EoL (80%)"
                    value={fmt(degResult.summary.eol_years, 1)}
                    unit="yrs"
                    tone="success"
                    sublabel={`Warranty utilization ${fmt(degResult.economics.cycle_life_fraction_consumed * 100, 2)}%`}
                  />
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Multi-Year State of Health (SoH) Trajectory"
                  description={`Arrhenius aging at ${degResult.aging.mean_temp_c}°C (${degResult.summary.chemistry}, ${DEFAULT_DEGRADATION_LIFE_YEARS}-yr project horizon)`}
                  height={300}
                  loading={degLoading}
                >
                  {sohChartOption && <EChartsBase option={sohChartOption} height={300} />}
                </ChartCard>

                <ChartCard
                  title="ASTM E1049-85 Rainflow DoD Cycle Histogram"
                  description={`Max DoD ${fmt(degResult.rainflow.max_dod * 100, 1)}% · Mean DoD ${fmt(degResult.rainflow.mean_dod * 100, 1)}%`}
                  height={300}
                  loading={degLoading}
                >
                  {rainflowChartOption && <EChartsBase option={rainflowChartOption} height={300} />}
                </ChartCard>
              </div>
            </>
          )}
        </TabsContent>

        {/* ── TAB 3: P15 Capacity Sweep ──────────────────────────────────── */}
        <TabsContent value="sweep" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>2D PV × BESS Capacity Sweep &amp; Sensitivity Grid</CardTitle>
              <CardDescription>
                Evaluates PV kWp × BESS kWh grid combinations against site demand and tariffs to pinpoint minimum annualized total cost and payback.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-3 lg:grid-cols-6">
              <Field>
                <FieldLabel>PV Min / Max (kWp)</FieldLabel>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    min={0}
                    aria-label="PV minimum kWp"
                    value={sweepPvMin}
                    onChange={(e) => setSweepPvMin(parseNum(e.target.value, 0))}
                  />
                  <Input
                    type="number"
                    min={0}
                    aria-label="PV maximum kWp"
                    value={sweepPvMax}
                    onChange={(e) => setSweepPvMax(parseNum(e.target.value, 120))}
                  />
                </div>
              </Field>

              <Field>
                <FieldLabel>BESS Min / Max (kWh)</FieldLabel>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    min={0}
                    aria-label="BESS minimum kWh"
                    value={sweepBessMin}
                    onChange={(e) => setSweepBessMin(parseNum(e.target.value, 0))}
                  />
                  <Input
                    type="number"
                    min={0}
                    aria-label="BESS maximum kWh"
                    value={sweepBessMax}
                    onChange={(e) => setSweepBessMax(parseNum(e.target.value, 160))}
                  />
                </div>
              </Field>

              <Field>
                <FieldLabel>Grid Steps (PV / BESS)</FieldLabel>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    min={2}
                    max={12}
                    aria-label="PV grid steps"
                    value={sweepPvSteps}
                    onChange={(e) => setSweepPvSteps(Math.max(2, Math.min(12, Math.round(parseNum(e.target.value, 5)))))}
                  />
                  <Input
                    type="number"
                    min={2}
                    max={12}
                    aria-label="BESS grid steps"
                    value={sweepBessSteps}
                    onChange={(e) => setSweepBessSteps(Math.max(2, Math.min(12, Math.round(parseNum(e.target.value, 5)))))}
                  />
                </div>
              </Field>

              <Field>
                <FieldLabel>Import / Export (€/kWh)</FieldLabel>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    step={0.01}
                    min={0}
                    aria-label="Import tariff EUR per kWh"
                    value={sweepImportTariff}
                    onChange={(e) => setSweepImportTariff(parseNum(e.target.value, 0.29))}
                  />
                  <Input
                    type="number"
                    step={0.01}
                    min={0}
                    aria-label="Export tariff EUR per kWh"
                    value={sweepExportTariff}
                    onChange={(e) => setSweepExportTariff(parseNum(e.target.value, 0.07))}
                  />
                </div>
              </Field>

              <Field>
                <FieldLabel>Peak Charge (€/kW·yr)</FieldLabel>
                <Input
                  type="number"
                  min={0}
                  value={sweepDemandCharge}
                  onChange={(e) => setSweepDemandCharge(parseNum(e.target.value, 40))}
                />
              </Field>

              <div className="flex items-end">
                <Button onClick={() => void executeCapacitySweep()} disabled={sweepLoading || !token} className="w-full">
                  <Play className="mr-1.5 size-3.5" aria-hidden="true" />
                  {sweepLoading ? 'Sweeping…' : 'Run Sweep Grid'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {sweepError && <Alert variant="danger" title="Capacity sweep failed" description={sweepError} />}

          {sweepResult && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="success">
                  <CheckCircle2 className="mr-1 size-3.5" aria-hidden="true" />
                  Optimal Sizing: {fmt(sweepResult.optimal.pv_kwp, 0)} kWp PV + {fmt(sweepResult.optimal.bess_kwh, 0)} kWh BESS
                </Badge>
                <Badge variant="brand">
                  Saves €{fmt(sweepResult.baseline_delta.annualized_cost_savings_eur, 0)}/yr ({fmt(sweepResult.baseline_delta.annualized_cost_reduction_pct, 1)}%)
                </Badge>
              </div>

              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardStat
                    label="Optimal Annualized Cost"
                    value={`€${fmt(sweepResult.optimal.annualized_total_cost_eur, 0)}`}
                    sublabel={`Baseline €${fmt(sweepResult.baseline.annualized_total_cost_eur, 0)}/yr`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Simple Payback"
                    value={fmt(sweepResult.optimal.payback_years, 1)}
                    unit="yrs"
                    tone="brand"
                    sublabel={`NPV €${fmt(sweepResult.optimal.npv_eur, 0)}`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Self-Sufficiency"
                    value={fmt(sweepResult.optimal.self_sufficiency_pct, 1)}
                    unit="%"
                    tone="success"
                    sublabel={`+${fmt(sweepResult.baseline_delta.self_sufficiency_gain_pct_points, 1)} pp vs baseline`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Peak Import Reduction"
                    value={fmt(sweepResult.baseline_delta.peak_import_reduction_kw, 1)}
                    unit="kW"
                    sublabel={`Peak ${fmt(sweepResult.optimal.peak_import_kw, 1)} kW`}
                  />
                </Card>
              </div>

              <ChartCard
                title="PV × BESS 2D Sensitivity Heatmap"
                description="Hover cells to inspect exact sizing metrics across the sweep domain."
                height={340}
                loading={sweepLoading}
                actions={
                  <Select
                    value={sweepMetric}
                    onValueChange={(val) => setSweepMetric(val as SweepHeatmapMetric)}
                  >
                    <SelectTrigger className="w-52">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="annualized_total_cost_eur">Annualized Total Cost (€)</SelectItem>
                      <SelectItem value="self_sufficiency_pct">Self-Sufficiency (%)</SelectItem>
                      <SelectItem value="npv_eur">Net Present Value (€)</SelectItem>
                      <SelectItem value="peak_import_kw">Peak Grid Import (kW)</SelectItem>
                    </SelectContent>
                  </Select>
                }
              >
                {sweepHeatmapOption && <EChartsBase option={sweepHeatmapOption} height={340} />}
              </ChartCard>

              <Card>
                <CardHeader>
                  <CardTitle>Top Sizing Configurations (Ranked by Annualized Cost)</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>PV (kWp)</TableHead>
                        <TableHead>BESS (kWh)</TableHead>
                        <TableHead>Annualized Cost (€)</TableHead>
                        <TableHead>Savings vs Base (€/yr)</TableHead>
                        <TableHead>Payback (yrs)</TableHead>
                        <TableHead>Self-Suff. (%)</TableHead>
                        <TableHead>Peak Import (kW)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {[...sweepResult.grid]
                        .sort((a, b) => a.annualized_total_cost_eur - b.annualized_total_cost_eur)
                        .slice(0, 8)
                        .map((cell) => {
                          const isOpt =
                            cell.pv_kwp === sweepResult.optimal.pv_kwp &&
                            cell.bess_kwh === sweepResult.optimal.bess_kwh
                          return (
                            <TableRow key={`${cell.pv_kwp}-${cell.bess_kwh}`}>
                              <TableCell className="font-mono">
                                {fmt(cell.pv_kwp, 0)}
                                {isOpt && (
                                  <Badge variant="success" size="xs" className="ml-2">
                                    Optimal
                                  </Badge>
                                )}
                              </TableCell>
                              <TableCell className="font-mono">{fmt(cell.bess_kwh, 0)}</TableCell>
                              <TableCell className="font-mono">€{fmt(cell.annualized_total_cost_eur, 0)}</TableCell>
                              <TableCell className="font-mono">€{fmt(cell.annualized_cost_savings_eur, 0)}</TableCell>
                              <TableCell className="font-mono">{fmt(cell.payback_years, 1)}</TableCell>
                              <TableCell className="font-mono">{fmt(cell.self_sufficiency_pct, 1)}%</TableCell>
                              <TableCell className="font-mono">{fmt(cell.peak_import_kw, 1)}</TableCell>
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

        {/* ── TAB 4: P16 Conformal Price Forecasting ─────────────────────── */}
        <TabsContent value="conformal" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>Conformal Day-Ahead Price Forecasting &amp; BESS Risk Bands</CardTitle>
              <CardDescription>
                Distribution-free prediction intervals (Split / ACI / Rolling Weighted) with conservative BESS arbitrage worst-case dominance guarantees.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6">
              <Field>
                <FieldLabel>Conformal Method</FieldLabel>
                <Select
                  value={confMethod}
                  onValueChange={(val) => setConfMethod(val as ConformalMethod)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="split">Split Conformal</SelectItem>
                    <SelectItem value="aci">Adaptive Conformal (ACI)</SelectItem>
                    <SelectItem value="rolling">Weighted Rolling (EnbPI)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>Residual Mode</FieldLabel>
                <Select
                  value={confMode}
                  onValueChange={(val) => setConfMode(val as ConformalMode)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="symmetric">Symmetric</SelectItem>
                    <SelectItem value="asymmetric">Asymmetric Signed</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>Miscoverage α</FieldLabel>
                <Select
                  value={String(confAlpha)}
                  onValueChange={(val) => setConfAlpha(parseNum(val, 0.1))}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="0.05">0.05 (95% target)</SelectItem>
                    <SelectItem value="0.1">0.10 (90% target)</SelectItem>
                    <SelectItem value="0.2">0.20 (80% target)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>BESS Capacity (kWh)</FieldLabel>
                <Input
                  type="number"
                  min={10}
                  value={confBessKwh}
                  onChange={(e) => setConfBessKwh(parseNum(e.target.value, 100))}
                />
              </Field>

              <Field>
                <FieldLabel>BESS Power (kW)</FieldLabel>
                <Input
                  type="number"
                  min={5}
                  value={confBessKw}
                  onChange={(e) => setConfBessKw(parseNum(e.target.value, 50))}
                />
              </Field>

              <div className="flex items-end">
                <Button onClick={() => void executeConformal()} disabled={confLoading || !token} className="w-full">
                  <Play className="mr-1.5 size-3.5" aria-hidden="true" />
                  {confLoading ? 'Calibrating…' : 'Run Conformal'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {confError && <Alert variant="danger" title="Conformal forecast failed" description={confError} />}

          {confResult && (
            <>
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardStat
                    label="Empirical Coverage (PICP)"
                    value={fmt((confResult.diagnostics?.picp ?? 0) * 100, 1)}
                    unit="%"
                    tone="success"
                    sublabel={`Target ${fmt((1 - confAlpha) * 100, 0)}%`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Mean Band Width"
                    value={fmt(confResult.diagnostics?.mean_width, 1)}
                    unit="€/MWh"
                    sublabel={`Winkler ${fmt(confResult.diagnostics?.winkler_score, 1)}`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Robust Worst-Case Profit"
                    value={`€${fmt(confResult.bess_arbitrage?.robust_schedule.worst_case_profit_eur, 2)}`}
                    tone="brand"
                    sublabel={`Point worst-case €${fmt(confResult.bess_arbitrage?.point_schedule.worst_case_profit_eur, 2)}`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Worst-Case Dominance Margin"
                    value={`+€${fmt(confResult.bess_arbitrage?.summary.worst_case_dominance_margin_eur, 2)}`}
                    sublabel={`Robust point €${fmt(confResult.bess_arbitrage?.robust_schedule.point_profit_eur, 2)}`}
                  />
                </Card>
              </div>

              <ChartCard
                title="Conformal Day-Ahead Price Prediction Fan"
                description="Shaded interval [p_lo, p_hi] around point forecast with realized clearing prices."
                height={340}
                loading={confLoading}
              >
                {conformalChartOption && <EChartsBase option={conformalChartOption} height={340} />}
              </ChartCard>
            </>
          )}
        </TabsContent>

        {/* ── TAB 5: P17 Weather-Normalised M&V ──────────────────────────── */}
        <TabsContent value="ipmvp" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>Weather-Normalised IPMVP Option C M&amp;V &amp; ISO 50001 EnPI</CardTitle>
              <CardDescription>
                Change-point OLS weather regression (2P/3P/5P), ASHRAE Guideline 14 CV(RMSE)/NMBE/FSU validation, and CUSUM avoided-energy tracking.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field>
                <FieldLabel>Change-Point Model</FieldLabel>
                <Select
                  value={mvModelType}
                  onValueChange={(val) => setMvModelType(val as IpmvpModelType)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="3P_H">3P Heating (3P_H)</SelectItem>
                    <SelectItem value="3P_C">3P Cooling (3P_C)</SelectItem>
                    <SelectItem value="5P">5P Heating + Cooling</SelectItem>
                    <SelectItem value="2P">2P Linear</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>ASHRAE 14 Granularity</FieldLabel>
                <Select
                  value={mvGranularity}
                  onValueChange={(val) => setMvGranularity(val as IpmvpGranularity)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="monthly">Monthly (CV≤15%, |NMBE|≤5%)</SelectItem>
                    <SelectItem value="hourly">Hourly (CV≤30%, |NMBE|≤10%)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel>EnPI Floor Area (m²)</FieldLabel>
                <Input
                  type="number"
                  min={100}
                  value={mvFloorArea}
                  onChange={(e) => setMvFloorArea(parseNum(e.target.value, 2500))}
                />
              </Field>

              <Field>
                <FieldLabel>ECM Savings Scenario (%)</FieldLabel>
                <Input
                  type="number"
                  min={0}
                  max={50}
                  value={mvSavingsTargetPct}
                  onChange={(e) => setMvSavingsTargetPct(parseNum(e.target.value, 18))}
                />
              </Field>

              <div className="flex items-end">
                <Button onClick={() => void executeIpmvp()} disabled={mvLoading || !token} className="w-full">
                  <Play className="mr-1.5 size-3.5" aria-hidden="true" />
                  {mvLoading ? 'Verifying…' : 'Run M&V Audit'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {mvError && <Alert variant="danger" title="IPMVP M&V failed" description={mvError} />}

          {mvResult && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={mvResult.ashrae14_verification.ashrae14_compliant ? 'success' : 'danger'}>
                  ASHRAE 14: {mvResult.ashrae14_verification.ashrae14_compliant ? 'Compliant' : 'Non-Compliant'}
                </Badge>
                <Badge variant={mvResult.audit_summary.mv_verified ? 'brand' : 'warning'}>
                  M&amp;V Savings: {mvResult.audit_summary.mv_verified ? 'Statistically Verified' : 'Review Uncertainty'}
                </Badge>
              </div>

              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
                <Card>
                  <CardStat
                    label="CV(RMSE)"
                    value={fmt(mvResult.ashrae14_verification.cv_rmse_pct, 2)}
                    unit="%"
                    tone={mvResult.ashrae14_verification.cv_rmse_pass ? 'success' : 'danger'}
                    sublabel={`Limit ≤ ${mvResult.ashrae14_verification.max_cv_rmse_pct}%`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="NMBE"
                    value={fmt(mvResult.ashrae14_verification.nmbe_pct, 2)}
                    unit="%"
                    tone={mvResult.ashrae14_verification.nmbe_pass ? 'success' : 'danger'}
                    sublabel={`Limit ±${mvResult.ashrae14_verification.max_abs_nmbe_pct}%`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Baseline Fit R²"
                    value={fmt(mvResult.ashrae14_verification.r_squared, 3)}
                    sublabel={`FSU ${fmt(mvResult.ashrae14_verification.fsu_pct, 1)}%`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Avoided Energy"
                    value={fmt(mvResult.audit_summary.total_avoided_kwh, 0)}
                    unit="kWh"
                    tone="brand"
                    sublabel={`${fmt(mvResult.audit_summary.savings_pct, 1)}% savings`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="ISO 50006 EnPI Gain"
                    value={fmt(mvResult.audit_summary.enpi_improvement_pct, 1)}
                    unit="%"
                    tone="success"
                    sublabel={`${fmt(mvResult.reporting_savings.enpi_reporting, 2)} vs ${fmt(mvResult.reporting_savings.enpi_baseline, 2)} kWh/m²`}
                  />
                </Card>
              </div>

              <ChartCard
                title="Adjusted Weather Baseline vs Reporting Energy & CUSUM Savings"
                description="ISO 50006 cumulative sum (CUSUM) of weather-normalised avoided energy."
                height={340}
                loading={mvLoading}
              >
                {ipmvpChartOption && <EChartsBase option={ipmvpChartOption} height={340} />}
              </ChartCard>
            </>
          )}
        </TabsContent>

        {/* ── TAB 6: P19 OpenADR 3.0 DR Simulator ────────────────────────── */}
        <TabsContent value="dr" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>OpenADR 3.0 DR Event Simulator &amp; High-X-of-Y CBL Settlement</CardTitle>
              <CardDescription>
                Simulates OpenADR 3.0 Dynamic Operating Envelope (DOE) events, constructs High-X-of-Y Customer Baseline Load, and settles curtailment payouts.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6">
              <Field>
                <FieldLabel>Event Window Steps</FieldLabel>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    min={1}
                    max={14}
                    aria-label="Event start step"
                    value={drStartStep}
                    onChange={(e) => {
                      const start = Math.max(1, Math.min(14, Math.round(parseNum(e.target.value, 8))))
                      setDrStartStep(start)
                      if (drEndStep <= start) setDrEndStep(Math.min(16, start + 2))
                    }}
                  />
                  <Input
                    type="number"
                    min={2}
                    max={16}
                    aria-label="Event end step"
                    value={drEndStep}
                    onChange={(e) =>
                      setDrEndStep(Math.max(drStartStep + 1, Math.min(16, Math.round(parseNum(e.target.value, 12)))))
                    }
                  />
                </div>
              </Field>

              <Field>
                <FieldLabel>Committed Shed (kW)</FieldLabel>
                <Input
                  type="number"
                  min={5}
                  max={100}
                  value={drCommittedKw}
                  onChange={(e) => setDrCommittedKw(parseNum(e.target.value, 35))}
                />
              </Field>

              <Field>
                <FieldLabel>Energy Payout (€/kWh)</FieldLabel>
                <Input
                  type="number"
                  step={0.05}
                  min={0}
                  value={drEnergyPayment}
                  onChange={(e) => setDrEnergyPayment(parseNum(e.target.value, 0.85))}
                />
              </Field>

              <Field>
                <FieldLabel>High X of Y Days</FieldLabel>
                <div className="flex gap-2">
                  <Input
                    type="number"
                    min={1}
                    max={drYDays}
                    aria-label="CBL X days"
                    value={drXDays}
                    onChange={(e) => setDrXDays(Math.max(1, Math.min(drYDays, Math.round(parseNum(e.target.value, 4)))))}
                  />
                  <Input
                    type="number"
                    min={1}
                    max={10}
                    aria-label="CBL Y days"
                    value={drYDays}
                    onChange={(e) => {
                      const nextY = Math.max(1, Math.min(10, Math.round(parseNum(e.target.value, 5))))
                      setDrYDays(nextY)
                      if (drXDays > nextY) setDrXDays(nextY)
                    }}
                  />
                </div>
              </Field>

              <Field>
                <FieldLabel>Same-Day CBL Adjustment</FieldLabel>
                <div className="flex h-9 items-center gap-2">
                  <Switch checked={drUseAdjustedCbl} onCheckedChange={setDrUseAdjustedCbl} />
                  <Text size="xs" tone="soft">
                    {drUseAdjustedCbl ? 'Adjusted' : 'Unadjusted'}
                  </Text>
                </div>
              </Field>

              <div className="flex items-end">
                <Button onClick={() => void executeOpenAdrDr()} disabled={drLoading || !token} className="w-full">
                  <Play className="mr-1.5 size-3.5" aria-hidden="true" />
                  {drLoading ? 'Settling…' : 'Simulate DR Event'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {drError && <Alert variant="danger" title="DR simulation failed" description={drError} />}

          {drResult && (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  variant={
                    drResult.mv_settlement.compliance_status === 'PASS'
                      ? 'success'
                      : drResult.mv_settlement.compliance_status === 'PARTIAL'
                        ? 'warning'
                        : 'danger'
                  }
                >
                  <Activity className="mr-1 size-3.5" aria-hidden="true" />
                  DR Compliance: {drResult.mv_settlement.compliance_status}
                </Badge>
                <Badge variant={drResult.doe_enforcement.compliant ? 'brand' : 'danger'}>
                  DOE Envelope: {drResult.doe_enforcement.compliant ? 'Compliant' : `${drResult.doe_enforcement.violation_count} Violations`}
                </Badge>
                <Badge variant="outline">
                  CBL Factor: {fmt(drResult.cbl.adjustment_factor, 3)}× ({drResult.cbl.selected_day_ids.length} selected days)
                </Badge>
              </div>

              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardStat
                    label="Verified Curtailment"
                    value={fmt(drResult.mv_settlement.verified_reduction_kwh, 2)}
                    unit="kWh"
                    tone="success"
                    sublabel={`Avg shed ${fmt(drResult.mv_settlement.average_reduction_kw, 1)} kW`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Performance Ratio"
                    value={fmt(drResult.mv_settlement.performance_ratio * 100, 1)}
                    unit="%"
                    sublabel={`Committed ${fmt(drResult.mv_settlement.committed_reduction_kw, 1)} kW`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Net Event Payout"
                    value={`€${fmt(drResult.mv_settlement.net_payout_eur, 2)}`}
                    tone="brand"
                    sublabel={`Gross €${fmt(drResult.mv_settlement.gross_payout_eur, 2)} · Penalty €${fmt(drResult.mv_settlement.penalty_eur, 2)}`}
                  />
                </Card>
                <Card>
                  <CardStat
                    label="Rebound / Shortfall"
                    value={fmt(drResult.mv_settlement.shortfall_kwh, 2)}
                    unit="kWh"
                    sublabel={`Rebound ${fmt(drResult.mv_settlement.rebound_kwh, 2)} kWh`}
                  />
                </Card>
              </div>

              <ChartCard
                title="High-X-of-Y Customer Baseline (CBL) vs Metered Load & OpenADR DOE Limit"
                description="Shaded region marks the dispatched OpenADR 3.0 curtailment event window."
                height={340}
                loading={drLoading}
              >
                {drChartOption && <EChartsBase option={drChartOption} height={340} />}
              </ChartCard>
            </>
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
