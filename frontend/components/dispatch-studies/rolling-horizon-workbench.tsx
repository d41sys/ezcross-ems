'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import { DashboardPageShell } from '@/components/layout'
import type { EChartsOption } from 'echarts'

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
  CheckWorkbenchIcon,
  CodeBlock,
  DispatchWaveIcon,
  DownloadWorkbenchIcon,
  EmptyState,
  Field,
  FieldLabel,
  Input,
  PageHeader,
  PeakBatteryIcon,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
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
  WarningWorkbenchIcon,
} from '@/components/ui'
import {
  buildStudyManifest,
  createSampleIntradayRedispatchRequest,
  createSampleRollingHorizonRequest,
  getEnvironments,
  runIntradayRedispatchStudy,
  runRollingHorizonStudy,
  type DispatchDataSource,
  type Environment,
  type IntradayRedispatchResponse,
  type RollingHorizonStudyResponse,
  type StudyManifestResponse,
} from '@/lib/api'

const EChartsBase = dynamic(
  () => import('@/components/charts/echarts-base').then((m) => ({ default: m.EChartsBase })),
  {
    ssr: false,
    loading: () => <Skeleton className="h-80 w-full rounded-md" aria-label="Loading dispatch chart" />,
  },
)

const DATA_SOURCE_BADGE: Record<
  DispatchDataSource,
  { label: string; variant: 'success' | 'info' | 'brand' | 'warning' }
> = {
  database_simulation: { label: 'DB Simulation', variant: 'success' },
  database_environment_with_user_series: { label: 'DB Environment + Series', variant: 'info' },
  user_supplied: { label: 'User Supplied', variant: 'brand' },
  sample_preset: { label: 'Sample scenario (explicitly labelled)', variant: 'warning' },
}

function fmtNum(val: number | null | undefined, digits = 2): string {
  if (val == null || !Number.isFinite(val)) return '—'
  return val.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtSigned(val: number | null | undefined, suffix = '', digits = 2): string {
  if (val == null || !Number.isFinite(val)) return '—'
  const sign = val > 0 ? '+' : ''
  return `${sign}${fmtNum(val, digits)}${suffix}`
}

function parseOptionalNonNegFloat(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const n = Number(trimmed)
  return Number.isFinite(n) && n >= 0 ? n : null
}

function parseOptionalInt(raw: string): number | null {
  const trimmed = raw.trim()
  if (!trimmed) return null
  const n = Number(trimmed)
  return Number.isInteger(n) && n >= 1 ? n : null
}

export function RollingHorizonWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken

  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [simulationIdInput, setSimulationIdInput] = useState<string>('')
  const [lookaheadInput, setLookaheadInput] = useState<string>('4')
  const [exportLimitInput, setExportLimitInput] = useState<string>('0')
  const [loadErrorPctInput, setLoadErrorPctInput] = useState<string>('10')
  const [pvErrorPctInput, setPvErrorPctInput] = useState<string>('-12')
  const [seedInput, setSeedInput] = useState<string>('42')

  const [activeTab, setActiveTab] = useState<string>('rolling-horizon')
  const [rollingResult, setRollingResult] = useState<RollingHorizonStudyResponse | null>(null)
  const [intradayResult, setIntradayResult] = useState<IntradayRedispatchResponse | null>(null)
  const [verifiedManifest, setVerifiedManifest] = useState<StudyManifestResponse | null>(null)
  const [manifestMatch, setManifestMatch] = useState<boolean | null>(null)

  const [runningRolling, setRunningRolling] = useState<boolean>(false)
  const [runningIntraday, setRunningIntraday] = useState<boolean>(false)
  const [verifyingManifest, setVerifyingManifest] = useState<boolean>(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((envs) => {
        if (!cancelled) setEnvironments(envs)
      })
      .catch(() => {
        if (!cancelled) setEnvironments([])
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const parsedEnvId = useMemo(
    () => (selectedEnvId === 'none' ? null : parseOptionalInt(selectedEnvId)),
    [selectedEnvId],
  )
  const parsedSimId = useMemo(() => parseOptionalInt(simulationIdInput), [simulationIdInput])

  const handleRunRolling = useCallback(
    async (useSamplePreset: boolean) => {
      if (!token) {
        setErrorMessage('Sign in to run dispatch studies against the backend API.')
        return
      }
      setErrorMessage(null)
      setRunningRolling(true)
      setVerifiedManifest(null)
      setManifestMatch(null)

      const lookahead = Math.max(1, Math.min(96, Number(lookaheadInput) || 4))
      const seed = Number.isInteger(Number(seedInput)) ? Number(seedInput) : 42
      const gridExportLimit = parseOptionalNonNegFloat(exportLimitInput)
      const loadErrorPct = Number.isFinite(Number(loadErrorPctInput)) ? Number(loadErrorPctInput) : 0
      const pvErrorPct = Number.isFinite(Number(pvErrorPctInput)) ? Number(pvErrorPctInput) : 0

      try {
        const payload =
          !useSamplePreset && parsedSimId !== null
            ? {
                simulation_id: parsedSimId,
                environment_id: parsedEnvId,
                load_error_pct: loadErrorPct,
                pv_error_pct: pvErrorPct,
                lookahead_steps: lookahead,
                grid_export_limit_kw: gridExportLimit,
                seed,
              }
            : createSampleRollingHorizonRequest({
                environment_id: useSamplePreset ? null : parsedEnvId,
                ...(useSamplePreset || parsedEnvId === null ? {} : { bess: null }),
                lookahead_steps: lookahead,
                grid_export_limit_kw: gridExportLimit,
                seed,
                is_sample_preset: useSamplePreset || parsedEnvId === null,
              })

        const res = await runRollingHorizonStudy(token, payload)
        setRollingResult(res)
      } catch (err) {
        setErrorMessage(err instanceof Error ? err.message : 'Rolling-horizon dispatch request failed.')
      } finally {
        setRunningRolling(false)
      }
    },
    [
      token,
      parsedSimId,
      parsedEnvId,
      lookaheadInput,
      exportLimitInput,
      loadErrorPctInput,
      pvErrorPctInput,
      seedInput,
    ],
  )

  const handleRunIntraday = useCallback(
    async (useSamplePreset: boolean) => {
      if (!token) {
        setErrorMessage('Sign in to run intraday re-dispatch studies.')
        return
      }
      setErrorMessage(null)
      setRunningIntraday(true)
      try {
        const sample = createSampleIntradayRedispatchRequest()
        const payload =
          !useSamplePreset && parsedEnvId !== null
            ? {
                ...sample,
                environment_id: parsedEnvId,
                bess: null,
                is_sample_preset: false,
              }
            : sample
        const res = await runIntradayRedispatchStudy(token, payload)
        setIntradayResult(res)
      } catch (err) {
        setErrorMessage(err instanceof Error ? err.message : 'Intraday re-dispatch request failed.')
      } finally {
        setRunningIntraday(false)
      }
    },
    [token, parsedEnvId],
  )

  const handleVerifyManifest = useCallback(async () => {
    if (!token) {
      setErrorMessage('Sign in to verify study manifest hashes.')
      return
    }
    setErrorMessage(null)
    setVerifyingManifest(true)
    try {
      const sourceManifest = rollingResult?.manifest
      const seed = sourceManifest?.seed ?? (Number.isInteger(Number(seedInput)) ? Number(seedInput) : 42)
      const expectedAlgorithmParams = rollingResult
        ? rollingResult.algorithm_params
        : { lookahead_steps: Math.max(1, Number(lookaheadInput) || 4) }
      const res = await buildStudyManifest(token, {
        environment_id: sourceManifest ? null : parsedEnvId,
        site_hash: sourceManifest?.site_hash ?? (parsedEnvId === null ? 'manual-site-hash-v1' : null),
        dataset_version: sourceManifest?.dataset_version ?? 'manual-check-v1',
        dataset_hash: sourceManifest?.dataset_hash ?? '0'.repeat(64),
        algorithm_id: sourceManifest?.algorithm_id ?? 'rolling_horizon_dispatch_v1',
        algorithm_params: expectedAlgorithmParams,
        baseline_id: sourceManifest?.baseline_id ?? 'uncontrolled_baseline',
        seed,
        horizon_steps: sourceManifest?.horizon_steps ?? 24,
        timestep_minutes: sourceManifest?.timestep_minutes ?? 60,
      })
      setVerifiedManifest(res)
      if (sourceManifest) {
        const matches =
          res.study_fingerprint_sha256 === sourceManifest.study_fingerprint_sha256 &&
          res.algorithm_params_hash === sourceManifest.algorithm_params_hash
        setManifestMatch(matches)
        if (!matches) {
          setErrorMessage(
            `Manifest SHA-256 verification mismatch: expected ${sourceManifest.study_fingerprint_sha256}, received ${res.study_fingerprint_sha256}.`,
          )
        }
      } else {
        const valid = res.study_fingerprint_sha256.length === 64
        setManifestMatch(valid)
        if (!valid) {
          setErrorMessage('Manifest SHA-256 verification failed: invalid fingerprint length.')
        }
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Study manifest verification failed.')
    } finally {
      setVerifyingManifest(false)
    }
  }, [token, rollingResult, parsedEnvId, seedInput, lookaheadInput])

  const handleDownloadManifest = useCallback(() => {
    const manifest = rollingResult?.manifest ?? verifiedManifest
    if (!manifest) return
    const shortSha = manifest.study_fingerprint_sha256.slice(0, 12)
    const blob = new Blob([JSON.stringify(manifest, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const anchor = document.createElement('a')
    anchor.href = url
    anchor.download = `study-manifest-${shortSha}.json`
    anchor.click()
    URL.revokeObjectURL(url)
  }, [rollingResult, verifiedManifest])

  const rollingChartOption = useMemo<EChartsOption>(() => {
    if (!rollingResult) return {}
    const { series, horizon_steps } = rollingResult
    const labels = Array.from({ length: horizon_steps }, (_, idx) => `t+${idx}`)
    const daCommitted = series.net_grid_kw.map((net, idx) =>
      Number((net - series.deviation_kw[idx]).toFixed(3)),
    )
    const socPct = series.soc.map((s) => Number((s * 100).toFixed(2)))

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'cross' } },
      legend: {
        top: 0,
        data: [
          'DA Committed (kW)',
          'RT Net Grid (kW)',
          'Uncontrolled Baseline (kW)',
          'BESS Power (+dis / -chg kW)',
          'SoC (%)',
        ],
      },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: [
        { left: 56, right: 24, top: 42, height: '42%' },
        { left: 56, right: 56, top: '62%', height: '28%' },
      ],
      xAxis: [
        { type: 'category', data: labels, gridIndex: 0, axisLabel: { show: false } },
        { type: 'category', data: labels, gridIndex: 1 },
      ],
      yAxis: [
        { type: 'value', name: 'Grid (kW)', gridIndex: 0 },
        { type: 'value', name: 'BESS (kW)', gridIndex: 1 },
        { type: 'value', name: 'SoC (%)', min: 0, max: 100, gridIndex: 1, position: 'right' },
      ],
      series: [
        {
          name: 'DA Committed (kW)',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          lineStyle: { type: 'dashed', width: 2 },
          data: daCommitted,
        },
        {
          name: 'RT Net Grid (kW)',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          lineStyle: { width: 2.5 },
          data: series.net_grid_kw.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'Uncontrolled Baseline (kW)',
          type: 'line',
          xAxisIndex: 0,
          yAxisIndex: 0,
          lineStyle: { width: 1.5, opacity: 0.7 },
          data: series.baseline_net_grid_kw.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'BESS Power (+dis / -chg kW)',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: series.bess_power_kw.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'SoC (%)',
          type: 'line',
          xAxisIndex: 1,
          yAxisIndex: 2,
          smooth: true,
          data: socPct,
        },
      ],
    }
  }, [rollingResult])

  const intradayChartOption = useMemo<EChartsOption>(() => {
    if (!intradayResult) return {}
    const bm = intradayResult.benchmarks
    const rows = [
      { label: 'Hold-DA Baseline', data: bm.hold_da_baseline },
      { label: 'RT BESS Only', data: bm.rt_bess_only },
      { label: 'ID + RT Re-Dispatch', data: bm.id_and_rt_redispatch },
      { label: 'Perfect-Foresight Oracle', data: bm.perfect_foresight_oracle },
    ]
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: {
        top: 0,
        data: ['DA Cost', 'ID Trade + Fee', 'BRP Imbalance', 'Degradation + VOLL'],
      },
      grid: { left: 56, right: 24, top: 40, bottom: 36 },
      xAxis: { type: 'category', data: rows.map((r) => r.label) },
      yAxis: { type: 'value', name: 'Cost (EUR)' },
      series: [
        {
          name: 'DA Cost',
          type: 'bar',
          stack: 'cost',
          data: rows.map((r) => Number(r.data.da_cost_eur.toFixed(2))),
        },
        {
          name: 'ID Trade + Fee',
          type: 'bar',
          stack: 'cost',
          data: rows.map((r) =>
            Number((r.data.id_trade_cost_eur + r.data.id_fee_eur).toFixed(2)),
          ),
        },
        {
          name: 'BRP Imbalance',
          type: 'bar',
          stack: 'cost',
          data: rows.map((r) => Number(r.data.brp_imbalance_cost_eur.toFixed(2))),
        },
        {
          name: 'Degradation + VOLL',
          type: 'bar',
          stack: 'cost',
          data: rows.map((r) =>
            Number((r.data.degradation_cost_eur + r.data.voll_cost_eur).toFixed(2)),
          ),
        },
      ],
    }
  }, [intradayResult])

  const activeManifest = rollingResult?.manifest ?? verifiedManifest
  const activeDataSource = rollingResult?.data_source ?? intradayResult?.data_source ?? null

  return (
    <DashboardPageShell>
      <PageHeader
        eyebrow="DISPATCH STUDIES · TWO-STAGE DA -> RT & SIDC"
        title="Rolling-Horizon Dispatch & Intraday Re-Dispatch"
        description="Evaluate day-ahead schedule tracking, SIDC continuous intraday re-trading, ADR 0003 revenue separation, and deterministic SHA-256 study manifests against uncontrolled baselines."
        icon={<DispatchWaveIcon />}
        badge={
          activeDataSource ? (
            <Badge variant={DATA_SOURCE_BADGE[activeDataSource].variant}>
              {DATA_SOURCE_BADGE[activeDataSource].label}
            </Badge>
          ) : null
        }
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              disabled={runningRolling}
              onClick={() => handleRunRolling(true)}
            >
              Sample scenario (explicitly labelled)
            </Button>
            <Button
              type="button"
              disabled={runningRolling}
              onClick={() => handleRunRolling(false)}
            >
              {runningRolling ? 'Running study…' : 'Run DA -> RT Study'}
            </Button>
          </div>
        }
      />

      {errorMessage && (
        <Alert variant="danger" aria-live="assertive">
          <AlertTitle>Dispatch study error</AlertTitle>
          <AlertDescription>{errorMessage}</AlertDescription>
        </Alert>
      )}

      {/* Study Configuration & DB Hydration Panel */}
      <Card>
        <CardHeader>
          <CardTitle>Study Hydration & Dispatch Constraints</CardTitle>
          <CardDescription>
            Hydrate real BESS assets and schedules from a database Environment or completed Simulation, or launch the explicitly labelled 24-hour sample scenario.
          </CardDescription>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6">
          <Field className="lg:col-span-2">
            <FieldLabel>Database Environment</FieldLabel>
            <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
              <SelectTrigger aria-label="Database Environment">
                <SelectValue placeholder="None (direct / sample)" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">None (direct / sample)</SelectItem>
                {environments.map((env) => (
                  <SelectItem key={env.id} value={String(env.id)}>
                    #{env.id} · {env.name} ({env.country})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </Field>

          <Field>
            <FieldLabel>Simulation ID (optional)</FieldLabel>
            <Input
              type="number"
              min={1}
              placeholder="e.g. 12"
              value={simulationIdInput}
              onChange={(e) => setSimulationIdInput(e.target.value)}
            />
          </Field>

          <Field>
            <FieldLabel>Lookahead steps</FieldLabel>
            <Input
              type="number"
              min={1}
              max={96}
              value={lookaheadInput}
              onChange={(e) => setLookaheadInput(e.target.value)}
            />
          </Field>

          <Field>
            <FieldLabel>Export limit (kW)</FieldLabel>
            <Input
              type="number"
              min={0}
              step="0.5"
              placeholder="0 = zero-export"
              value={exportLimitInput}
              onChange={(e) => setExportLimitInput(e.target.value)}
            />
          </Field>

          <Field>
            <FieldLabel>Seed</FieldLabel>
            <Input
              type="number"
              value={seedInput}
              onChange={(e) => setSeedInput(e.target.value)}
            />
          </Field>

          {parsedSimId !== null && (
            <>
              <Field>
                <FieldLabel>Sim load error (%)</FieldLabel>
                <Input
                  type="number"
                  step="1"
                  value={loadErrorPctInput}
                  onChange={(e) => setLoadErrorPctInput(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel>Sim PV error (%)</FieldLabel>
                <Input
                  type="number"
                  step="1"
                  value={pvErrorPctInput}
                  onChange={(e) => setPvErrorPctInput(e.target.value)}
                />
              </Field>
            </>
          )}
        </CardContent>
      </Card>

      <Tabs value={activeTab} onValueChange={setActiveTab}>
        <TabsList>
          <TabsTrigger value="rolling-horizon">DA → RT Rolling-Horizon</TabsTrigger>
          <TabsTrigger value="intraday-redispatch">Intraday SIDC Re-Dispatch</TabsTrigger>
          <TabsTrigger value="study-manifest">Study Manifest (SHA-256)</TabsTrigger>
        </TabsList>

        {/* Tab 1: DA -> RT Rolling-Horizon */}
        <TabsContent value="rolling-horizon" className="mt-4 flex flex-col gap-6">
          {!rollingResult ? (
            <EmptyState
              icon={<DispatchWaveIcon />}
              title="No rolling-horizon study run yet"
              description="Select a completed Simulation ID above or click 'Sample scenario (explicitly labelled)' to compute baseline vs controlled dispatch deltas and a deterministic SHA-256 study manifest."
              action={
                <Button type="button" onClick={() => handleRunRolling(true)}>
                  Run sample scenario (explicitly labelled)
                </Button>
              }
            />
          ) : (
            <>
              {/* Hydration provenance & manifest strip */}
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={DATA_SOURCE_BADGE[rollingResult.data_source].variant}>
                    {DATA_SOURCE_BADGE[rollingResult.data_source].label}
                  </Badge>
                  <Badge variant="outline">
                    Baseline: {rollingResult.baseline_label}
                  </Badge>
                  <Badge
                    variant={
                      rollingResult.summary.zero_export_violations === 0 ? 'success' : 'danger'
                    }
                  >
                    Zero-export violations: {rollingResult.summary.zero_export_violations}
                  </Badge>
                  <Badge
                    variant={
                      rollingResult.summary.import_limit_violations === 0 ? 'success' : 'danger'
                    }
                  >
                    Import-limit violations: {rollingResult.summary.import_limit_violations}
                  </Badge>
                  <Badge
                    variant={rollingResult.summary.soc_violations === 0 ? 'success' : 'danger'}
                  >
                    SoC violations: {rollingResult.summary.soc_violations}
                  </Badge>
                </div>
                <Badge variant="brand">
                  SHA-256: {rollingResult.manifest.study_fingerprint_sha256.slice(0, 16)}…
                </Badge>
              </div>

              {rollingResult.hydration_notes.length > 0 && (
                <Alert variant="info">
                  <AlertTitle>DB Hydration Provenance</AlertTitle>
                  <AlertDescription>
                    {rollingResult.hydration_notes.join(' ')}
                  </AlertDescription>
                </Alert>
              )}

              {/* Baseline-Delta KPI Strip + ADR 0003 Revenue Separation */}
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="Deviation Reduction"
                      value={fmtNum(rollingResult.summary.deviation_reduction_pct, 1)}
                      unit="%"
                      tone="success"
                      sublabel={`${fmtNum(rollingResult.summary.total_deviation_kwh, 1)} vs ${fmtNum(rollingResult.summary.baseline_total_deviation_kwh, 1)} kWh`}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="Imbalance Cost Delta"
                      value={fmtSigned(rollingResult.summary.imbalance_cost_delta_eur, ' EUR')}
                      tone={rollingResult.summary.imbalance_cost_delta_eur <= 0 ? 'success' : 'danger'}
                      sublabel={`RT ${fmtNum(rollingResult.summary.imbalance_cost_eur)} vs Base ${fmtNum(rollingResult.summary.baseline_imbalance_cost_eur)} EUR`}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="Avoided Retail Cost (ADR 0003)"
                      value={fmtNum(rollingResult.summary.avoided_cost_eur)}
                      unit="EUR"
                      tone="blue"
                      sublabel={`Delta vs base: ${fmtSigned(rollingResult.summary.avoided_cost_eur - rollingResult.summary.baseline_avoided_cost_eur, ' EUR')}`}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="Market Revenue (ADR 0003)"
                      value={fmtNum(rollingResult.summary.market_revenue_eur)}
                      unit="EUR"
                      tone="violet"
                      sublabel={
                        rollingResult.scorecard.revenue_streams.streams_separated
                          ? 'Strictly separated from bill savings'
                          : 'Unseparated'
                      }
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="Peak Import Delta"
                      value={fmtSigned(
                        rollingResult.summary.peak_import_kw -
                          rollingResult.summary.baseline_peak_import_kw,
                        ' kW',
                        1,
                      )}
                      tone={
                        rollingResult.summary.peak_import_kw <=
                        rollingResult.summary.baseline_peak_import_kw
                          ? 'success'
                          : 'warning'
                      }
                      sublabel={`${fmtNum(rollingResult.summary.peak_import_kw, 1)} vs ${fmtNum(rollingResult.summary.baseline_peak_import_kw, 1)} kW`}
                    />
                  </CardContent>
                </Card>
              </div>

              {/* Dual-Trajectory ECharts */}
              <Card>
                <CardHeader>
                  <CardTitle>DA Committed vs RT Net Grid & BESS Trajectory</CardTitle>
                  <CardDescription>
                    Receding-horizon tracking ({rollingResult.lookahead_steps}-step lookahead,{' '}
                    {rollingResult.timestep_minutes}-min steps) against uncontrolled baseline.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={rollingChartOption} height={420} />
                </CardContent>
              </Card>

              {/* DigiRES O1-O5 Baseline-Delta Scorecard */}
              <Card>
                <CardHeader className="flex flex-row items-center justify-between gap-4">
                  <div>
                    <CardTitle>DigiRES O1–O5 Baseline-Delta Scorecard</CardTitle>
                    <CardDescription>
                      Explicit candidate vs {rollingResult.baseline_label} deltas with ADR 0003 revenue stream separation.
                    </CardDescription>
                  </div>
                  <Badge
                    variant={
                      rollingResult.scorecard.all_evaluated_targets_met ? 'success' : 'info'
                    }
                  >
                    Targets met: {rollingResult.scorecard.targets_met_count} /{' '}
                    {rollingResult.scorecard.targets_evaluated_count}
                  </Badge>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Objective</TableHead>
                        <TableHead>Metric</TableHead>
                        <TableHead>Baseline</TableHead>
                        <TableHead>Controlled</TableHead>
                        <TableHead>Delta</TableHead>
                        <TableHead>Delta (%)</TableHead>
                        <TableHead>Target (%)</TableHead>
                        <TableHead>Status</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {Object.entries(rollingResult.scorecard.objectives).map(([key, entry]) => (
                        <TableRow key={key}>
                          <TableCell>
                            <Badge variant="outline" size="sm">
                              {entry.objective}
                            </Badge>
                          </TableCell>
                          <TableCell>{entry.metric}</TableCell>
                          <TableCell className="tabular-nums">{fmtNum(entry.baseline)}</TableCell>
                          <TableCell className="tabular-nums">{fmtNum(entry.candidate)}</TableCell>
                          <TableCell className="tabular-nums">
                            {fmtSigned(entry.delta_abs)}
                          </TableCell>
                          <TableCell className="tabular-nums">
                            {fmtSigned(entry.delta_pct, '%', 1)}
                          </TableCell>
                          <TableCell className="tabular-nums">
                            {entry.direction === 'lower_is_better' ? '≤ ' : '≥ '}
                            {fmtSigned(entry.target_delta_pct, '%', 1)}
                          </TableCell>
                          <TableCell>
                            {entry.met === null ? (
                              <Badge variant="neutral" size="sm">
                                N/A
                              </Badge>
                            ) : entry.met ? (
                              <Badge variant="success" size="sm">
                                Met
                              </Badge>
                            ) : (
                              <Badge variant="warning" size="sm">
                                Below target
                              </Badge>
                            )}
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

        {/* Tab 2: Intraday SIDC Re-Dispatch */}
        <TabsContent value="intraday-redispatch" className="mt-4 flex flex-col gap-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <Text size="sm" tone="muted">
              Three-stage causal pipeline: Stage 1 Day-Ahead → Stage 2 SIDC/XBID Continuous Intraday → Stage 3 Real-Time BESS Recourse.
            </Text>
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={runningIntraday}
                onClick={() => handleRunIntraday(true)}
              >
                Sample SIDC scenario (explicitly labelled)
              </Button>
              <Button
                type="button"
                disabled={runningIntraday}
                onClick={() => handleRunIntraday(false)}
              >
                {runningIntraday ? 'Solving 3-stage DP…' : 'Run Intraday Re-Dispatch'}
              </Button>
            </div>
          </div>

          {!intradayResult ? (
            <EmptyState
              icon={<PeakBatteryIcon />}
              title="No intraday SIDC re-dispatch study run yet"
              description="Compare Hold-DA Baseline, RT BESS Only, Full SIDC ID + RT Re-Dispatch, and the Perfect-Foresight Oracle."
              action={
                <Button type="button" onClick={() => handleRunIntraday(true)}>
                  Run sample SIDC scenario (explicitly labelled)
                </Button>
              }
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={DATA_SOURCE_BADGE[intradayResult.data_source].variant}>
                  {DATA_SOURCE_BADGE[intradayResult.data_source].label}
                </Badge>
                <Badge variant="outline">
                  Horizon: {intradayResult.horizon_steps} steps ({intradayResult.dt_hours} h/step)
                </Badge>
              </div>

              {intradayResult.hydration_notes.length > 0 && (
                <Alert variant="info">
                  <AlertTitle>DB Hydration Notes</AlertTitle>
                  <AlertDescription>{intradayResult.hydration_notes.join(' ')}</AlertDescription>
                </Alert>
              )}

              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="ID + RT Savings vs Hold-DA"
                      value={fmtSigned(intradayResult.deltas.id_rt_vs_hold_da_savings_eur, ' EUR')}
                      tone="success"
                      sublabel="Total economic gain over locked DA"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="ID + RT Savings vs RT BESS"
                      value={fmtSigned(intradayResult.deltas.id_rt_vs_rt_bess_savings_eur, ' EUR')}
                      tone="blue"
                      sublabel="Incremental value of SIDC trading"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="Information Regret vs Oracle"
                      value={fmtNum(intradayResult.deltas.information_regret_eur)}
                      unit="EUR"
                      tone="warning"
                      sublabel={`Hold-DA regret: ${fmtNum(intradayResult.deltas.hold_da_information_regret_eur)} EUR`}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-5">
                    <CardStat
                      label="Imbalance Volume Reduction"
                      value={fmtNum(
                        intradayResult.deltas.imbalance_volume_reduction_vs_hold_da_kwh,
                        1,
                      )}
                      unit="kWh"
                      tone="success"
                      sublabel="vs Hold-DA baseline"
                    />
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>4-Benchmark Economic Cost Attribution</CardTitle>
                  <CardDescription>
                    Stacked cost components across Hold-DA Baseline, RT BESS Only, SIDC ID + RT Re-Dispatch, and Perfect-Foresight Oracle.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={intradayChartOption} height={360} />
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Benchmark Ledger & Physical Residuals</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Benchmark</TableHead>
                        <TableHead>Total Cost (EUR)</TableHead>
                        <TableHead>DA Cost</TableHead>
                        <TableHead>ID Trade + Fee</TableHead>
                        <TableHead>BRP Imbalance</TableHead>
                        <TableHead>Imbalance Vol (kWh)</TableHead>
                        <TableHead>Final SoC (kWh)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {(
                        [
                          ['Hold-DA Baseline', intradayResult.benchmarks.hold_da_baseline],
                          ['RT BESS Only', intradayResult.benchmarks.rt_bess_only],
                          ['ID + RT Re-Dispatch', intradayResult.benchmarks.id_and_rt_redispatch],
                          [
                            'Perfect-Foresight Oracle',
                            intradayResult.benchmarks.perfect_foresight_oracle,
                          ],
                        ] as const
                      ).map(([name, bm]) => (
                        <TableRow key={name}>
                          <TableCell className="font-medium">{name}</TableCell>
                          <TableCell className="tabular-nums font-semibold">
                            {fmtNum(bm.total_cost_eur)}
                          </TableCell>
                          <TableCell className="tabular-nums">{fmtNum(bm.da_cost_eur)}</TableCell>
                          <TableCell className="tabular-nums">
                            {fmtNum(bm.id_trade_cost_eur + bm.id_fee_eur)}
                          </TableCell>
                          <TableCell className="tabular-nums">
                            {fmtNum(bm.brp_imbalance_cost_eur)}
                          </TableCell>
                          <TableCell className="tabular-nums">
                            {fmtNum(bm.total_imbalance_volume_kwh, 1)}
                          </TableCell>
                          <TableCell className="tabular-nums">
                            {fmtNum(bm.final_soc_kwh, 1)}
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

        {/* Tab 3: Study Manifest (SHA-256) */}
        <TabsContent value="study-manifest" className="mt-4 flex flex-col gap-6">
          <Card>
            <CardHeader className="flex flex-wrap items-center justify-between gap-4 sm:flex-row">
              <div>
                <CardTitle>Canonical Reproducible Study Manifest (SHA-256)</CardTitle>
                <CardDescription>
                  Key-order invariant cryptographic fingerprint binding site configuration, dataset hash, algorithm parameters, baseline, and seed.
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  variant="outline"
                  disabled={verifyingManifest}
                  onClick={handleVerifyManifest}
                >
                  {verifyingManifest ? 'Verifying…' : 'Verify deterministic re-hash'}
                </Button>
                <Button
                  type="button"
                  disabled={!activeManifest}
                  onClick={handleDownloadManifest}
                >
                  <DownloadWorkbenchIcon className="mr-1.5 size-4" />
                  Download JSON
                </Button>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              {manifestMatch !== null && (
                <Alert variant={manifestMatch ? 'success' : 'warning'}>
                  <AlertTitle className="flex items-center gap-2">
                    {manifestMatch ? (
                      <CheckWorkbenchIcon className="size-4" />
                    ) : (
                      <WarningWorkbenchIcon className="size-4" />
                    )}
                    {manifestMatch
                      ? 'Deterministic SHA-256 verification passed'
                      : 'Manifest hash verification mismatch'}
                  </AlertTitle>
                  <AlertDescription>
                    Verified fingerprint: {verifiedManifest?.study_fingerprint_sha256}
                  </AlertDescription>
                </Alert>
              )}

              {!activeManifest ? (
                <EmptyState
                  title="No study manifest generated yet"
                  description="Run a rolling-horizon study or click 'Verify deterministic re-hash' to generate a canonical SHA-256 study manifest."
                />
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="brand">
                      study_fingerprint_sha256: {activeManifest.study_fingerprint_sha256}
                    </Badge>
                    <Badge variant="outline">v{activeManifest.manifest_version}</Badge>
                    <Badge variant="neutral">seed={activeManifest.seed}</Badge>
                  </div>

                  <CodeBlock
                    language="json"
                    filename={`study-manifest-${activeManifest.study_fingerprint_sha256.slice(0, 12)}.json`}
                    code={JSON.stringify(activeManifest, null, 2)}
                  />
                </>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
