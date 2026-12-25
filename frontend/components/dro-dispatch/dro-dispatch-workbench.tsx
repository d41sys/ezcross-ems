'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useRouter } from 'next/navigation'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'
import { Activity, CheckCircle2, RefreshCw, ShieldCheck, SlidersHorizontal, TrendingDown } from '@/components/ui/solar-icons'

import { DashboardPageShell } from '@/components/layout'
import { EChartsBase } from '@/components/charts/echarts-base'
import { DroDispatchLoading } from '@/components/dro-dispatch/dro-dispatch-loading'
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
  FieldLabel,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Slider,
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
import {
  DEFAULT_FRONTIER_RADII_KWH,
  SAMPLE_DRO_BRP_PRESET,
  getDroRadiusFrontier,
  getEnvironments,
  solveDroDispatch,
  type DroComparatorSummary,
  type DroDispatchSolveRequest,
  type DroDispatchSolveResponse,
  type DroRadiusFrontierRequest,
  type DroRadiusFrontierResponse,
  type Environment,
} from '@/lib/api'

const SAMPLE_ENV_VALUE = '__sample_preset__'

function formatEur(value: number): string {
  return `€${value.toFixed(2)}`
}

function formatSignedEur(value: number): string {
  const sign = value > 0 ? '+' : value < 0 ? '-' : ''
  return `${sign}€${Math.abs(value).toFixed(2)}`
}

function formatSignedKwh(value: number): string {
  const sign = value > 0 ? '+' : value < 0 ? '-' : ''
  return `${sign}${Math.abs(value).toFixed(1)} kWh`
}

function formatHourLabels(horizonSteps: number): string[] {
  return Array.from({ length: horizonSteps }, (_, idx) => `${String(idx).padStart(2, '0')}:00`)
}

export function DroDispatchWorkbench() {
  const { data: session, status } = useSession()
  const router = useRouter()
  const token = session?.user?.accessToken

  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>(SAMPLE_ENV_VALUE)
  const [radiusKwh, setRadiusKwh] = useState<number>(SAMPLE_DRO_BRP_PRESET.wasserstein_radius_kwh)
  const [riskAversion, setRiskAversion] = useState<number>(SAMPLE_DRO_BRP_PRESET.risk_aversion ?? 0.0)
  const [meanShiftKw, setMeanShiftKw] = useState<string>(
    String(SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.mean_shift_kw ?? 4.0),
  )
  const [tailSpikeKw, setTailSpikeKw] = useState<string>(
    String(SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.tail_spike_kw ?? 16.0),
  )
  const [tailProbability, setTailProbability] = useState<number>(
    SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.tail_probability ?? 0.25,
  )

  const [activeTab, setActiveTab] = useState<string>('dispatch')
  const [solveResult, setSolveResult] = useState<DroDispatchSolveResponse | null>(null)
  const [frontierResult, setFrontierResult] = useState<DroRadiusFrontierResponse | null>(null)
  const [solving, setSolving] = useState<boolean>(false)
  const [sweeping, setSweeping] = useState<boolean>(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  useEffect(() => {
    if (status === 'unauthenticated') {
      router.push('/auth/login')
    }
  }, [status, router])

  // Load user's database environments (React StrictMode safe)
  useEffect(() => {
    if (!token) return
    let alive = true
    void getEnvironments(token)
      .then((list) => {
        if (alive) setEnvironments(list)
      })
      .catch(() => {
        if (alive) showEnvironmentsFailed()
      })
    return () => {
      alive = false
    }
  }, [token])

  const buildBasePayload = useCallback((): Omit<DroDispatchSolveRequest, 'wasserstein_radius_kwh'> => {
    const parsedMean = Number.parseFloat(meanShiftKw)
    const parsedSpike = Number.parseFloat(tailSpikeKw)
    const envNum = selectedEnvId === SAMPLE_ENV_VALUE ? null : Number.parseInt(selectedEnvId, 10)
    const {
      wasserstein_radius_kwh: _unusedRadius,
      battery: sampleBattery,
      grid_import_limit_kw: sampleImp,
      grid_export_limit_kw: sampleExp,
      ...restPreset
    } = SAMPLE_DRO_BRP_PRESET

    const usingDbEnv = envNum !== null && Number.isFinite(envNum)
    return {
      ...restPreset,
      environment_id: usingDbEnv ? envNum : null,
      is_sample_preset: !usingDbEnv,
      // When an Environment is chosen, omit battery & grid caps so the backend hydrates real DB assets.
      battery: usingDbEnv ? null : sampleBattery,
      grid_import_limit_kw: usingDbEnv ? null : sampleImp,
      grid_export_limit_kw: usingDbEnv ? null : sampleExp,
      risk_aversion: riskAversion,
      out_of_sample_shift: {
        mean_shift_kw: Number.isFinite(parsedMean) ? parsedMean : 0.0,
        variance_scale: SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.variance_scale ?? 1.3,
        tail_spike_kw: Number.isFinite(parsedSpike) && parsedSpike >= 0 ? parsedSpike : 0.0,
        tail_probability: tailProbability,
        n_test_scenarios: SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.n_test_scenarios ?? 24,
        seed: SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.seed ?? 42,
      },
    }
  }, [meanShiftKw, tailSpikeKw, selectedEnvId, riskAversion, tailProbability])

  const runSolveAndFrontier = useCallback(
    async (authToken: string) => {
      setErrorMessage(null)
      setSolving(true)
      setSweeping(true)
      try {
        const base = buildBasePayload()
        const solveReq: DroDispatchSolveRequest = {
          ...base,
          wasserstein_radius_kwh: radiusKwh,
        }
        const frontierReq: DroRadiusFrontierRequest = {
          ...base,
          radii_kwh: DEFAULT_FRONTIER_RADII_KWH,
        }
        const [solveRes, frontierRes] = await Promise.all([
          solveDroDispatch(authToken, solveReq),
          getDroRadiusFrontier(authToken, frontierReq),
        ])
        setSolveResult(solveRes)
        setFrontierResult(frontierRes)
      } catch (err) {
        const msg = err instanceof Error ? err.message : 'Failed to solve Wasserstein DRO dispatch'
        setErrorMessage(msg)
      } finally {
        setSolving(false)
        setSweeping(false)
      }
    },
    [buildBasePayload, radiusKwh],
  )

  // Initial solve on mount once token is ready (StrictMode safe: alive flag, no premature ref lock)
  useEffect(() => {
    if (!token) return
    let alive = true
    const runInitial = async () => {
      setErrorMessage(null)
      setSolving(true)
      setSweeping(true)
      try {
        const { wasserstein_radius_kwh: defaultRadius, ...base } = SAMPLE_DRO_BRP_PRESET
        const [solveRes, frontierRes] = await Promise.all([
          solveDroDispatch(token, { ...base, environment_id: null, wasserstein_radius_kwh: defaultRadius }),
          getDroRadiusFrontier(token, { ...base, environment_id: null, radii_kwh: DEFAULT_FRONTIER_RADII_KWH }),
        ])
        if (!alive) return
        setSolveResult(solveRes)
        setFrontierResult(frontierRes)
      } catch (err) {
        if (!alive) return
        const msg = err instanceof Error ? err.message : 'Failed to load initial Wasserstein DRO run'
        setErrorMessage(msg)
      } finally {
        if (alive) {
          setSolving(false)
          setSweeping(false)
        }
      }
    }
    void runInitial()
    return () => {
      alive = false
    }
  }, [token])

  const handleResetSample = () => {
    setSelectedEnvId(SAMPLE_ENV_VALUE)
    setRadiusKwh(SAMPLE_DRO_BRP_PRESET.wasserstein_radius_kwh)
    setRiskAversion(SAMPLE_DRO_BRP_PRESET.risk_aversion ?? 0.0)
    setMeanShiftKw(String(SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.mean_shift_kw ?? 4.0))
    setTailSpikeKw(String(SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.tail_spike_kw ?? 16.0))
    setTailProbability(SAMPLE_DRO_BRP_PRESET.out_of_sample_shift?.tail_probability ?? 0.25)
  }

  const daCommitmentOption = useMemo<EChartsOption>(() => {
    if (!solveResult) return {}
    const labels = formatHourLabels(solveResult.horizon_steps)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 52, right: 20, top: 20, bottom: 42 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'Net DA [kW]' },
      series: [
        {
          name: 'Deterministic P50',
          type: 'line',
          smooth: false,
          lineStyle: { type: 'dashed', width: 2 },
          data: solveResult.deterministic_p50_baseline.first_stage.da_net_kw.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'Empirical SAA (ε = 0)',
          type: 'line',
          smooth: false,
          lineStyle: { width: 2 },
          data: solveResult.empirical_saa_baseline.first_stage.da_net_kw.map((v) => Number(v.toFixed(2))),
        },
        {
          name: `W-DRO (ε = ${solveResult.wasserstein_radius_kwh} kWh)`,
          type: 'line',
          smooth: false,
          lineStyle: { width: 3 },
          areaStyle: { opacity: 0.12 },
          data: solveResult.wdro_solution.first_stage.da_net_kw.map((v) => Number(v.toFixed(2))),
        },
      ],
    }
  }, [solveResult])

  const socEnvelopeOption = useMemo<EChartsOption>(() => {
    if (!solveResult) return {}
    const labels = formatHourLabels(solveResult.horizon_steps)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 52, right: 20, top: 20, bottom: 42 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'BESS SoC [kWh]' },
      series: [
        {
          name: 'W-DRO Max SoC',
          type: 'line',
          lineStyle: { type: 'dotted', width: 1.5 },
          symbol: 'none',
          data: solveResult.wdro_solution.max_soc_kwh.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'W-DRO Mean SoC',
          type: 'line',
          lineStyle: { width: 2.5 },
          data: solveResult.wdro_solution.mean_soc_kwh.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'W-DRO Min SoC',
          type: 'line',
          lineStyle: { type: 'dotted', width: 1.5 },
          symbol: 'none',
          data: solveResult.wdro_solution.min_soc_kwh.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'Empirical SAA Mean SoC',
          type: 'line',
          lineStyle: { type: 'dashed', width: 2 },
          data: solveResult.empirical_saa_baseline.mean_soc_kwh.map((v) => Number(v.toFixed(2))),
        },
      ],
    }
  }, [solveResult])

  const frontierChartOption = useMemo<EChartsOption>(() => {
    if (!frontierResult) return {}
    const radiiLabels = frontierResult.points.map((pt) => `${pt.radius_kwh} kWh`)
    const recIdx = frontierResult.points.findIndex(
      (pt) => pt.radius_kwh === frontierResult.recommended_radius_kwh,
    )
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 60, right: 64, top: 28, bottom: 44 },
      xAxis: { type: 'category', data: radiiLabels, name: 'Wasserstein radius ε', nameLocation: 'middle', nameGap: 26 },
      yAxis: [
        { type: 'value', name: 'In-sample worst-case [€]', scale: true },
        { type: 'value', name: 'Out-of-sample cost [€]', scale: true },
      ],
      series: [
        {
          name: 'In-sample worst-case obj',
          type: 'line',
          yAxisIndex: 0,
          lineStyle: { width: 2.5 },
          data: frontierResult.points.map((pt) => Number(pt.worst_case_objective_eur.toFixed(2))),
        },
        {
          name: 'OOS CVaR95',
          type: 'line',
          yAxisIndex: 1,
          lineStyle: { width: 3 },
          data: frontierResult.points.map((pt) => Number(pt.oos_cvar95_eur.toFixed(2))),
          markPoint:
            recIdx >= 0
              ? {
                  data: [
                    {
                      name: 'Recommended ε*',
                      coord: [recIdx, Number(frontierResult.points[recIdx].oos_cvar95_eur.toFixed(2))],
                      value: `ε*=${frontierResult.recommended_radius_kwh}`,
                    },
                  ],
                }
              : undefined,
        },
        {
          name: 'OOS Expected cost',
          type: 'line',
          yAxisIndex: 1,
          lineStyle: { type: 'dashed', width: 2 },
          data: frontierResult.points.map((pt) => Number(pt.oos_expected_cost_eur.toFixed(2))),
        },
      ],
    }
  }, [frontierResult])

  if (status === 'loading' || (!solveResult && !errorMessage && solving)) {
    return <DroDispatchLoading />
  }

  const comparators: { label: string; badge: string; data: DroComparatorSummary }[] = solveResult
    ? [
        { label: 'Deterministic P50 baseline', badge: 'Baseline', data: solveResult.deterministic_p50_baseline },
        { label: 'Empirical SAA (ε = 0)', badge: 'SAA', data: solveResult.empirical_saa_baseline },
        {
          label: `Wasserstein DRO (ε = ${solveResult.wasserstein_radius_kwh} kWh)`,
          badge: 'W-DRO',
          data: solveResult.wdro_solution,
        },
      ]
    : []

  const delta = solveResult?.baseline_delta

  return (
    <DashboardPageShell data-testid="dro-dispatch-workbench">
      <PageHeader
        eyebrow="Distributionally robust dispatch"
        title="Wasserstein DRO Dispatch & Shift Stress"
        description="Compare deterministic and empirical baselines against Wasserstein DRO commitments and BESS reserves."
        badge={
          solveResult?.data_source === 'database_environment_with_user_scenarios' ? (
            <Badge variant="info" size="sm">
              DB environment hydrated
            </Badge>
          ) : (
            <Badge variant="warning" size="sm">
              Sample scenario (labelled)
            </Badge>
          )
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleResetSample}
              disabled={solving || sweeping}
            >
              Reset sample
            </Button>
            <Button
              type="button"
              variant="default"
              size="sm"
              disabled={!token || solving || sweeping}
              onClick={() => token && void runSolveAndFrontier(token)}
            >
              <RefreshCw className="mr-1.5 size-3.5" aria-hidden="true" />
              {solving || sweeping ? 'Solving…' : 'Solve & sweep frontier'}
            </Button>
          </div>
        }
        stats={
          delta
            ? [
                {
                  label: 'OOS CVaR95 vs P50',
                  value: `${delta.tail_cost_reduction_vs_p50_pct >= 0 ? '-' : '+'}${Math.abs(delta.tail_cost_reduction_vs_p50_pct).toFixed(1)}%`,
                  sublabel: `${formatSignedEur(delta.oos_cvar95_vs_p50_delta_eur)} tail delta`,
                  tone: delta.oos_cvar95_vs_p50_delta_eur <= 0 ? 'success' : 'warning',
                  icon: <TrendingDown aria-hidden="true" />,
                },
                {
                  label: 'Price of robustness',
                  value: formatEur(delta.price_of_robustness_eur),
                  sublabel: `Dual λ = €${delta.dual_lambda_eur_per_kwh.toFixed(3)}/kWh`,
                  tone: 'brand',
                  icon: <Activity aria-hidden="true" />,
                },
                {
                  label: 'DA hedge shift vs SAA',
                  value: formatSignedKwh(delta.da_hedge_shift_kwh),
                  sublabel: `ε = ${solveResult?.wasserstein_radius_kwh ?? 0} kWh ambiguity ball`,
                  tone: 'blue',
                  icon: <SlidersHorizontal aria-hidden="true" />,
                },
                {
                  label: 'Physics bounds',
                  value: delta.all_physics_bounds_respected ? 'Verified' : 'Violation',
                  sublabel: 'SoC, power & grid limits',
                  tone: delta.all_physics_bounds_respected ? 'success' : 'danger',
                  icon: <ShieldCheck aria-hidden="true" />,
                },
              ]
            : undefined
        }
      />

      {errorMessage ? (
        <Alert
          variant="danger"
          title="W-DRO calculation error"
          description={errorMessage}
          action={
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => token && void runSolveAndFrontier(token)}
            >
              Retry
            </Button>
          }
        />
      ) : null}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* Control rail */}
        <Card className="lg:col-span-4">
          <CardHeader>
            <CardTitle>Ambiguity Ball & Shift Controls</CardTitle>
            <CardDescription>
              Hydrate BESS & transformer limits from a saved environment or run the labelled EU BRP sample preset.
            </CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <div className="flex flex-col gap-1.5">
              <FieldLabel htmlFor="dro-env-select" className="text-xs font-medium text-(--text-soft)">
                Environment asset source
              </FieldLabel>
              <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                <SelectTrigger id="dro-env-select" aria-label="Environment asset source">
                  <SelectValue placeholder="Choose environment or sample preset" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={SAMPLE_ENV_VALUE}>
                    Sample scenario (labelled) — 120 kWh BESS
                  </SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      #{env.id} · {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <Slider
              label="Wasserstein radius ε [kWh]"
              showValue
              min={0}
              max={50}
              step={2.5}
              value={radiusKwh}
              onChange={setRadiusKwh}
            />

            <Slider
              label="CVaR risk aversion β"
              showValue
              min={0}
              max={1}
              step={0.1}
              value={riskAversion}
              onChange={setRiskAversion}
            />

            <Separator />

            <Text as="p" size="xs" weight="semibold" tone="soft">
              Out-of-sample distributional shift stress
            </Text>

            <div className="grid grid-cols-2 gap-3">
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="dro-mean-shift" className="text-xs text-(--text-muted)">
                  Mean shift [kW]
                </FieldLabel>
                <Input
                  id="dro-mean-shift"
                  type="number"
                  step="0.5"
                  value={meanShiftKw}
                  onChange={(e) => setMeanShiftKw(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="dro-tail-spike" className="text-xs text-(--text-muted)">
                  Tail spike [kW]
                </FieldLabel>
                <Input
                  id="dro-tail-spike"
                  type="number"
                  min="0"
                  step="1"
                  value={tailSpikeKw}
                  onChange={(e) => setTailSpikeKw(e.target.value)}
                />
              </div>
            </div>

            <Slider
              label="Tail event probability"
              showValue
              min={0}
              max={0.5}
              step={0.05}
              value={tailProbability}
              onChange={setTailProbability}
            />

            <Button
              type="button"
              variant="default"
              disabled={!token || solving || sweeping}
              onClick={() => token && void runSolveAndFrontier(token)}
            >
              {solving || sweeping ? 'Running HiGHS W-DRO…' : 'Run W-DRO Dispatch'}
            </Button>

            {solveResult && solveResult.hydration_notes.length > 0 ? (
              <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
                <Text as="p" size="xs" weight="semibold" className="mb-1.5">
                  Database hydration audit
                </Text>
                <ul className="space-y-1 text-xs text-(--text-soft)">
                  {solveResult.hydration_notes.map((note) => (
                    <li key={note}>{note}</li>
                  ))}
                </ul>
              </div>
            ) : null}
          </CardContent>
        </Card>

        {/* Results tabs */}
        <div className="flex flex-col gap-4 lg:col-span-8">
          <Tabs value={activeTab} onValueChange={setActiveTab}>
            <TabsList>
              <TabsTrigger value="dispatch">W-DRO vs SAA & P50 Dispatch</TabsTrigger>
              <TabsTrigger value="frontier">Wasserstein ε-Frontier & Shift Stress</TabsTrigger>
            </TabsList>

            <TabsContent value="dispatch" className="mt-4 flex flex-col gap-4">
              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>Day-Ahead Net Commitment Shift</CardTitle>
                      <CardDescription>
                        Active upward DA hedging under asymmetric deficit vs surplus imbalance settlement.
                      </CardDescription>
                    </div>
                    {delta ? (
                      <Badge
                        variant={delta.all_physics_bounds_respected ? 'success' : 'danger'}
                        size="sm"
                        icon={CheckCircle2}
                      >
                        {delta.all_physics_bounds_respected ? 'Physics bounds verified' : 'Bound warning'}
                      </Badge>
                    ) : null}
                  </div>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={daCommitmentOption} height={280} loading={solving} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>BESS State-of-Charge Reserve Envelope</CardTitle>
                  <CardDescription>
                    Mean and min–max scenario SoC trajectories comparing W-DRO reserve positioning against Empirical SAA.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={socEnvelopeOption} height={250} loading={solving} />
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent value="frontier" className="mt-4 flex flex-col gap-4">
              <Card>
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>Robustness vs Out-of-Sample Tail Risk Frontier</CardTitle>
                      <CardDescription>
                        In-sample worst-case dual objective versus out-of-sample shifted CVaR95 across ambiguity radii ε.
                      </CardDescription>
                    </div>
                    {frontierResult ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="brand" size="sm">
                          Recommended ε* = {frontierResult.recommended_radius_kwh} kWh
                        </Badge>
                        <Badge
                          variant={frontierResult.monotonicity_verified ? 'success' : 'danger'}
                          size="sm"
                        >
                          {frontierResult.monotonicity_verified ? 'Monotonicity verified' : 'Non-monotone'}
                        </Badge>
                      </div>
                    ) : null}
                  </div>
                </CardHeader>
                <CardContent className="flex flex-col gap-4">
                  {frontierResult ? (
                    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                      <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
                        <CardStat
                          label="Recommended ε*"
                          value={`${frontierResult.recommended_radius_kwh} kWh`}
                          sublabel="Minimizes OOS CVaR95"
                          tone="brand"
                        />
                      </div>
                      <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
                        <CardStat
                          label="Best OOS CVaR95"
                          value={formatEur(frontierResult.recommended_point.oos_cvar95_eur)}
                          sublabel={`vs P50 ${formatEur(frontierResult.deterministic_p50_baseline.oos_cvar95_eur)}`}
                          tone="success"
                        />
                      </div>
                      <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
                        <CardStat
                          label="Robustness premium at ε*"
                          value={formatEur(frontierResult.recommended_point.price_of_robustness_eur)}
                          sublabel={`Hedge ${formatSignedKwh(frontierResult.recommended_point.da_hedge_shift_kwh)}`}
                          tone="blue"
                        />
                      </div>
                    </div>
                  ) : null}

                  <EChartsBase option={frontierChartOption} height={290} loading={sweeping} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Shift-Regime Comparator Summary</CardTitle>
                  <CardDescription>
                    Apples-to-apples evaluation of all three committed DA schedules under identical shifted test scenarios.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table scrollable={false}>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Strategy</TableHead>
                        <TableHead className="text-right">In-sample E[Cost]</TableHead>
                        <TableHead className="text-right">OOS E[Cost]</TableHead>
                        <TableHead className="text-right">OOS CVaR95</TableHead>
                        <TableHead className="text-right">OOS Imbalance</TableHead>
                        <TableHead className="text-right">Physics</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {comparators.map((row) => (
                        <TableRow key={row.label}>
                          <TableCell className="font-medium">
                            <div className="flex items-center gap-2">
                              <span>{row.label}</span>
                              <Badge
                                variant={row.badge === 'W-DRO' ? 'brand' : 'neutral'}
                                size="xs"
                              >
                                {row.badge}
                              </Badge>
                            </div>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(row.data.in_sample_expected_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(row.data.oos_expected_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-semibold tabular-nums">
                            {formatEur(row.data.oos_cvar95_eur)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {row.data.oos_total_imbalance_volume_kwh.toFixed(1)} kWh
                          </TableCell>
                          <TableCell className="text-right">
                            <Badge
                              variant={row.data.all_physics_bounds_respected ? 'success' : 'danger'}
                              size="xs"
                            >
                              {row.data.all_physics_bounds_respected ? 'Valid' : 'Violation'}
                            </Badge>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </div>
      </div>
    </DashboardPageShell>
  )
}
