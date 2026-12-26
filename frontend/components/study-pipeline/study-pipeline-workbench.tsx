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
  CardTitle,
  ChartCard,
  CodeBlock,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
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
  type BadgeVariant,
} from '@/components/ui'
import { showEnvironmentsFailed } from '@/components/layout/environments-failed'
import { useChartTheme } from '@/hooks/use-chart-theme'
import {
  getEnvironments,
  runStudyPipeline,
  verifyStudyReplay,
  type DataSourceTag,
  type Environment,
  type ReplayVerifyResponse,
  type SamplePresetId,
  type StageStatus,
  type StudyPipelineRunResponse,
} from '@/lib/api'
import {
  StudyPipelineLoading,
} from '@/components/study-pipeline/study-pipeline-loading'

interface SamplePresetMeta {
  id: SamplePresetId
  label: string
  country: 'NL' | 'SE' | 'BE'
  summary: string
}

const SAMPLE_PRESETS: readonly SamplePresetMeta[] = [
  {
    id: 'nl_office_pv_bess',
    label: 'NL Commercial Office PV + BESS',
    country: 'NL',
    summary: '250 kWp PV · 150 kW / 400 kWh BESS · 400 kW grid',
  },
  {
    id: 'nl_congested_zero_export',
    label: 'NL Zero-Export Congested Industrial Site',
    country: 'NL',
    summary: '320 kWp PV · 200 kW / 500 kWh BESS · 0 kW hard export cap',
  },
  {
    id: 'se_campus_multi_energy',
    label: 'SE Campus Multi-Energy District',
    country: 'SE',
    summary: '280 kWp PV · 750 kWh BESS · 200 kWth HP + 400 kWhth TES',
  },
  {
    id: 'be_living_lab_lec',
    label: 'BE Living Lab Local Energy Community',
    country: 'BE',
    summary: '200 kWp PV · 320 kWh BESS · 66 kW EV Plaza · Heat Pump',
  },
] as const

const HORIZON_OPTIONS = [
  { value: '48', label: '48 hours (2 days)' },
  { value: '168', label: '168 hours (7 days)' },
  { value: '336', label: '336 hours (14 days)' },
] as const

function stageBadgeVariant(status: StageStatus): BadgeVariant {
  if (status === 'pass') return 'success'
  if (status === 'warn') return 'warning'
  return 'danger'
}

function dataSourceLabel(source: DataSourceTag): string {
  switch (source) {
    case 'database_timeseries':
      return 'DB Time Series'
    case 'database_assets_physics_profile':
      return 'DB Assets + Physics'
    case 'user_supplied':
      return 'User Supplied'
    case 'sample_preset':
      return 'Sample Preset'
  }
}

function dataSourceVariant(source: DataSourceTag): BadgeVariant {
  if (source === 'database_timeseries') return 'success'
  if (source === 'database_assets_physics_profile') return 'info'
  if (source === 'user_supplied') return 'brand'
  return 'warning'
}

function formatEur(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return new Intl.NumberFormat('en-IE', {
    style: 'currency',
    currency: 'EUR',
    maximumFractionDigits: 0,
  }).format(value)
}

function formatNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-IE', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function triggerFileDownload(filename: string, content: string, mimeType: string): void {
  const blob = new Blob([content], { type: mimeType })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

function buildMarkdownBrief(result: StudyPipelineRunResponse): string {
  const summary = result.portfolio_scorecard.portfolio_summary
  const bestId = summary.best_topsis_scenario_id
  const bestSc = result.portfolio_scorecard.scenario_scorecards[bestId]
  const lines = [
    `# District Energy Study Brief — ${result.site_validation.site_name}`,
    '',
    `- **Provenance**: ${result.is_sample ? (result.sample_label ?? 'Sample scenario (labelled)') : `Database Environment #${result.site_validation.environment_id}`}`,
    `- **Country**: ${result.site_validation.country}`,
    `- **Horizon**: ${result.profiles_summary.horizon_hours}h (annualization factor ${result.profiles_summary.annualization_factor}x)`,
    `- **Grid Limits**: ${result.site_validation.grid_import_limit_kw} kW import / ${result.site_validation.grid_export_limit_kw} kW export`,
    `- **Site Model Validation**: ${result.site_validation.overall_valid ? 'PASS' : 'FAIL'} (SHA-256: \`${result.site_validation.site_fingerprint_sha256}\`)`,
    '',
    '## Recommended Strategy (TOPSIS)',
    `- **Top Strategy**: \`${bestId}\``,
    `- **NPV**: ${formatEur(bestSc?.financial_summary.npv_eur)}`,
    `- **Annual Net Savings**: ${formatEur(bestSc?.cashflow_reconciliation.annual_net_savings_eur)} / yr`,
    `- **Simple Payback**: ${bestSc?.financial_summary.simple_payback_years !== null ? `${formatNum(bestSc?.financial_summary.simple_payback_years, 2)} yr` : 'N/A'}`,
    `- **OAT Top-Rank Stability**: ${formatNum(summary.top_rank_stability_rate * 100, 1)}%`,
    `- **Pareto Frontier**: ${summary.pareto_frontier.join(', ')}`,
    '',
    '## Reproducibility Manifest',
    `- **Study Fingerprint (SHA-256)**: \`${result.study_package.manifest.study_fingerprint_sha256}\``,
    `- **HMAC-SHA256 Signature**: \`${result.study_package.signature_hmac_sha256}\``,
    `- **Baseline ID**: \`${result.study_package.manifest.baseline_id}\``,
    `- **Seed**: ${result.study_package.manifest.seed}`,
  ]
  return lines.join('\n')
}

export function StudyPipelineWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedSource, setSelectedSource] = useState<string>('sample:nl_office_pv_bess')
  const [horizonHours, setHorizonHours] = useState<string>('168')
  const [seedInput, setSeedInput] = useState<string>('42')
  const [selectedCandidateId, setSelectedCandidateId] = useState<string>('')

  const [result, setResult] = useState<StudyPipelineRunResponse | null>(null)
  const [loading, setLoading] = useState<boolean>(false)
  const [error, setError] = useState<string | null>(null)

  const [replayResult, setReplayResult] = useState<ReplayVerifyResponse | null>(null)
  const [verifyingReplay, setVerifyingReplay] = useState<boolean>(false)
  const [replayError, setReplayError] = useState<string | null>(null)

  // StrictMode-safe DB environment hydration
  useEffect(() => {
    if (status !== 'authenticated' || !token) return
    let cancelled = false
    getEnvironments(token)
      .then((envs) => {
        if (!cancelled) setEnvironments(envs)
      })
      .catch(() => {
        if (!cancelled) showEnvironmentsFailed()
      })
    return () => {
      cancelled = true
    }
  }, [status, token])

  const executePipeline = useCallback(
    async (
      sourceValue: string,
      horizonStr: string,
      seedStr: string,
      signal?: AbortSignal,
    ): Promise<StudyPipelineRunResponse | null> => {
      if (!token) return null
      const parsedHorizon = Math.min(720, Math.max(24, Number.parseInt(horizonStr, 10) || 168))
      const parsedSeed = Math.max(0, Number.parseInt(seedStr, 10) || 42)
      const isEnv = sourceValue.startsWith('env:')
      const payload = isEnv
        ? {
            environment_id: Number.parseInt(sourceValue.slice(4), 10),
            horizon_hours: parsedHorizon,
            seed: parsedSeed,
          }
        : {
            sample_preset: sourceValue.slice(7) as SamplePresetId,
            horizon_hours: parsedHorizon,
            seed: parsedSeed,
          }
      return runStudyPipeline(token, payload, signal)
    },
    [token],
  )

  // StrictMode-safe initial auto-run gated strictly on committed React state
  useEffect(() => {
    if (status !== 'authenticated' || !token) return
    if (result !== null || error !== null) return
    let cancelled = false
    const controller = new AbortController()

    executePipeline(selectedSource, horizonHours, seedInput, controller.signal)
      .then((res) => {
        if (cancelled || !res) return
        setResult(res)
        setSelectedCandidateId(
          res.portfolio_scorecard.portfolio_summary.best_topsis_scenario_id,
        )
        setReplayResult(null)
        setReplayError(null)
      })
      .catch((err: unknown) => {
        if (cancelled) return
        if (err instanceof DOMException && err.name === 'AbortError') return
        setError(err instanceof Error ? err.message : 'Failed to run study pipeline.')
      })

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [status, token, result, error, executePipeline, selectedSource, horizonHours, seedInput])

  const handleRunClick = useCallback(async () => {
    if (!token) return
    setLoading(true)
    setError(null)
    setReplayResult(null)
    setReplayError(null)
    try {
      const res = await executePipeline(selectedSource, horizonHours, seedInput)
      if (res) {
        setResult(res)
        setSelectedCandidateId(
          res.portfolio_scorecard.portfolio_summary.best_topsis_scenario_id,
        )
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to run study pipeline.')
    } finally {
      setLoading(false)
    }
  }, [token, executePipeline, selectedSource, horizonHours, seedInput])

  const handleVerifyReplay = useCallback(async () => {
    if (!token || !result) return
    setVerifyingReplay(true)
    setReplayError(null)
    try {
      const res = await verifyStudyReplay(token, {
        study_package: result.study_package as unknown as Record<string, unknown>,
      })
      setReplayResult(res)
    } catch (err: unknown) {
      setReplayError(
        err instanceof Error ? err.message : 'Failed to verify study package replay.',
      )
    } finally {
      setVerifyingReplay(false)
    }
  }, [token, result])

  const activeCandidate = useMemo(() => {
    if (!result) return null
    return (
      result.dispatch_comparison.candidates.find(
        (c) => c.strategy_id === selectedCandidateId,
      ) ?? result.dispatch_comparison.candidates[0] ?? null
    )
  }, [result, selectedCandidateId])

  // Chart 1: Forecast P10/P50/P90 vs Actual Net Load
  const forecastChartOption = useMemo<EChartsOption>(() => {
    if (!result) return {}
    const ts = result.profiles_summary.timestamps.map((t) => t.slice(5, 16).replace('T', ' '))
    const actualNet = result.profiles_summary.actual_load_kw.map(
      (l, i) => +(l - (result.profiles_summary.actual_pv_kw[i] ?? 0)).toFixed(2),
    )
    const p10 = result.forecast_evaluation.forecast_net_load_p10_kw
    const p50 = result.forecast_evaluation.forecast_net_load_p50_kw
    const p90 = result.forecast_evaluation.forecast_net_load_p90_kw

    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 52, right: 20, top: 64, bottom: 32 },
      xAxis: {
        type: 'category',
        data: ts,
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'Net Load (kW)',
        nameGap: 14,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'P90 Upper',
          type: 'line',
          data: p90,
          symbol: 'none',
          lineStyle: { width: 1, type: 'dashed', color: chartTheme.series[2] },
        },
        {
          name: 'P10 Lower',
          type: 'line',
          data: p10,
          symbol: 'none',
          lineStyle: { width: 1, type: 'dashed', color: chartTheme.series[3] },
        },
        {
          name: 'Day-Ahead Forecast (P50)',
          type: 'line',
          data: p50,
          symbol: 'none',
          lineStyle: { width: 2, color: chartTheme.accent },
        },
        {
          name: 'Actual Net Load',
          type: 'line',
          data: actualNet,
          symbol: 'none',
          lineStyle: { width: 2, color: chartTheme.node.grid },
        },
      ],
    }
  }, [result, chartTheme])

  // Chart 2: Baseline vs Candidate Net Grid Overlay + BESS SoC
  const dispatchChartOption = useMemo<EChartsOption>(() => {
    if (!result || !activeCandidate) return {}
    const ts = result.profiles_summary.timestamps.map((t) => t.slice(5, 16).replace('T', ' '))
    const baseNet = result.dispatch_comparison.baseline.series.net_grid_kw
    const candNet = activeCandidate.series.net_grid_kw
    const socPct = activeCandidate.series.soc.map((s) => +(s * 100).toFixed(1))

    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 48, right: 52, top: 56, bottom: 32 },
      xAxis: {
        type: 'category',
        data: ts,
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Grid (kW)',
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
          name: 'No-Flex Baseline Net Grid',
          type: 'line',
          data: baseNet,
          symbol: 'none',
          lineStyle: { width: 1.5, type: 'dashed', color: chartTheme.axisColor },
        },
        {
          name: `${activeCandidate.label} Net Grid`,
          type: 'line',
          data: candNet,
          symbol: 'none',
          lineStyle: { width: 2.2, color: chartTheme.accent },
        },
        {
          name: 'BESS SoC (%)',
          type: 'line',
          yAxisIndex: 1,
          data: socPct,
          symbol: 'none',
          lineStyle: { width: 2, color: chartTheme.node.bess },
        },
      ],
    }
  }, [result, activeCandidate, chartTheme])

  // Chart 3: TOPSIS & Weighted-Sum MCDA Leaderboard
  const topsisChartOption = useMemo<EChartsOption>(() => {
    if (!result) return {}
    const leaderboard = result.portfolio_scorecard.mcda_ranking.topsis.leaderboard
    const wsScores = result.portfolio_scorecard.mcda_ranking.weighted_sum_minmax.scores

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { top: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 165, right: 24, top: 56, bottom: 28 },
      xAxis: {
        type: 'value',
        min: 0,
        max: 1,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: leaderboard.map((row) => row.scenario_id),
        axisLabel: { color: chartTheme.textColor },
      },
      series: [
        {
          name: 'TOPSIS Closeness',
          type: 'bar',
          data: leaderboard.map((row) => +row.score.toFixed(4)),
          itemStyle: { color: chartTheme.accent, borderRadius: [0, 4, 4, 0] },
        },
        {
          name: 'Weighted-Sum (Min-Max)',
          type: 'bar',
          data: leaderboard.map((row) => +(wsScores[row.scenario_id] ?? 0).toFixed(4)),
          itemStyle: { color: chartTheme.series[1], borderRadius: [0, 4, 4, 0] },
        },
      ],
    }
  }, [result, chartTheme])

  // Chart 4: Pareto Frontier Scatter (Annual Net Savings vs Abated CO2)
  const paretoChartOption = useMemo<EChartsOption>(() => {
    if (!result) return {}
    const frontierSet = new Set(result.portfolio_scorecard.portfolio_summary.pareto_frontier)
    const frontierPoints: Array<{ name: string; value: [number, number] }> = []
    const dominatedPoints: Array<{ name: string; value: [number, number] }> = []

    for (const sid of result.portfolio_scorecard.scenario_ids) {
      const sc = result.portfolio_scorecard.scenario_scorecards[sid]
      if (!sc) continue
      const savings = sc.cashflow_reconciliation.annual_net_savings_eur
      const co2 = sc.kpi_vector.abated_tco2e_per_yr ?? 0
      const pt = { name: sid, value: [+savings.toFixed(1), +co2.toFixed(2)] as [number, number] }
      if (frontierSet.has(sid)) frontierPoints.push(pt)
      else dominatedPoints.push(pt)
    }

    return {
      tooltip: {
        trigger: 'item',
        formatter: (params: unknown) => {
          const item = params as { name?: string; value?: [number, number] }
          const [sav, co2] = item.value ?? [0, 0]
          return `${item.name ?? ''}<br/>Annual Savings: ${formatEur(sav)}/yr<br/>CO2 Abated: ${formatNum(co2, 2)} tCO2e/yr`
        },
      },
      legend: { top: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { left: 68, right: 24, top: 56, bottom: 42 },
      xAxis: {
        type: 'value',
        name: 'Annual Net Savings (EUR/yr)',
        nameLocation: 'middle',
        nameGap: 26,
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      yAxis: {
        type: 'value',
        name: 'Abated tCO2e/yr',
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Pareto Frontier',
          type: 'scatter',
          symbolSize: 16,
          data: frontierPoints,
          itemStyle: { color: chartTheme.success },
        },
        {
          name: 'Dominated',
          type: 'scatter',
          symbolSize: 12,
          data: dominatedPoints,
          itemStyle: { color: chartTheme.axisColor },
        },
      ],
    }
  }, [result, chartTheme])

  const isInitialLoading =
    status === 'authenticated' && Boolean(token) && result === null && error === null

  if (status === 'loading' || isInitialLoading || (loading && result === null)) {
    return <StudyPipelineLoading />
  }

  const topScenarioId =
    result?.portfolio_scorecard.portfolio_summary.best_topsis_scenario_id ?? ''
  const topScorecard = result
    ? result.portfolio_scorecard.scenario_scorecards[topScenarioId]
    : undefined

  return (
    <DashboardPageShell
      header={
        <PageHeader
          size="sm"
          title="Study pipeline"
          description="Run an end-to-end site study from forecast and tariff billing to flexibility dispatch and reports."
          actions={
            result ? (
              <Badge variant={result.is_sample ? 'warning' : 'success'}>
                {result.is_sample
                  ? 'Sample scenario (labelled)'
                  : `Database Env #${result.site_validation.environment_id}`}
              </Badge>
            ) : null
          }
        />
      }
    >
      {/* Run Configuration Bar */}
      <Card>
        <CardContent className="flex flex-wrap items-end gap-4 pt-5">
          <div className="min-w-0 grow basis-full space-y-1.5 sm:min-w-72 sm:basis-0">
            <Text as="label" size="xs" weight="medium" tone="soft">
              Study Source (Database Environment or Labelled Sample)
            </Text>
            <Select value={selectedSource} onValueChange={setSelectedSource}>
              <SelectTrigger aria-label="Study source">
                <SelectValue placeholder="Select an environment or sample preset" />
              </SelectTrigger>
              <SelectContent>
                {environments.length > 0 && (
                  <SelectGroup>
                    <SelectLabel>Your Database Environments</SelectLabel>
                    {environments.map((env) => (
                      <SelectItem key={env.id} value={`env:${env.id}`}>
                        [Database] {env.name} ({env.country})
                      </SelectItem>
                    ))}
                  </SelectGroup>
                )}
                <SelectGroup>
                  <SelectLabel>Sample Scenarios (Labelled)</SelectLabel>
                  {SAMPLE_PRESETS.map((preset) => (
                    <SelectItem key={preset.id} value={`sample:${preset.id}`}>
                      [Sample] {preset.label} — {preset.summary}
                    </SelectItem>
                  ))}
                </SelectGroup>
              </SelectContent>
            </Select>
          </div>

          <div className="w-48 space-y-1.5">
            <Text as="label" size="xs" weight="medium" tone="soft">
              Horizon
            </Text>
            <Select value={horizonHours} onValueChange={setHorizonHours}>
              <SelectTrigger aria-label="Simulation horizon">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {HORIZON_OPTIONS.map((opt) => (
                  <SelectItem key={opt.value} value={opt.value}>
                    {opt.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="w-28 space-y-1.5">
            <Text as="label" size="xs" weight="medium" tone="soft">
              Seed
            </Text>
            <Input
              type="number"
              min={0}
              value={seedInput}
              onChange={(e) => setSeedInput(e.target.value)}
              aria-label="Random seed"
            />
          </div>

          <Button
            type="button"
            onClick={handleRunClick}
            disabled={loading || !token}
          >
            {loading ? (
              <>
                <Spinner size="sm" />
                Running pipeline…
              </>
            ) : (
              'Run 6-Stage Pipeline'
            )}
          </Button>
        </CardContent>
      </Card>

      {error && (
        <Alert variant="danger">
          <AlertTitle>Pipeline execution failed</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      {result && result.is_sample && (
        <Alert variant="warning">
          <AlertTitle>Sample scenario (labelled)</AlertTitle>
          <AlertDescription>
            {result.sample_label}. Select one of your saved Database Environments above to hydrate
            live buildings, assets, LEC transformer limits, and stored time-series profiles.
          </AlertDescription>
        </Alert>
      )}

      {result && (
        <>
          {/* 6-Stage Interactive Pipeline Stepper */}
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
            {result.pipeline_stages.map((stage) => (
              <Card key={stage.stage_id}>
                <CardHeader className="p-3.5">
                  <div className="flex items-center justify-between gap-2">
                    <Badge variant={stageBadgeVariant(stage.status)} size="xs">
                      Stage {stage.stage_number} · {stage.status.toUpperCase()}
                    </Badge>
                    {!result.is_sample && (
                      <Badge variant={dataSourceVariant(stage.data_source)} size="xs">
                        {dataSourceLabel(stage.data_source)}
                      </Badge>
                    )}
                  </div>
                  <CardTitle className="text-xs font-semibold">{stage.label}</CardTitle>
                  <CardDescription className="text-xs leading-snug">
                    {stage.summary}
                  </CardDescription>
                </CardHeader>
              </Card>
            ))}
          </div>

          {/* 3-Tab Analytical Workbench */}
          <Tabs defaultValue="audit-dispatch" className="space-y-4">
            <TabsList>
              <TabsTrigger value="audit-dispatch">
                Pipeline Audit &amp; Dispatch Overlay
              </TabsTrigger>
              <TabsTrigger value="scorecard-mcda">
                7-Pillar Scorecard &amp; MCDA Ranking
              </TabsTrigger>
              <TabsTrigger value="study-package">
                Shareable Study Package
              </TabsTrigger>
            </TabsList>

            {/* TAB 1: Pipeline Audit & Dispatch Overlay */}
            <TabsContent value="audit-dispatch" className="space-y-4">
              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                {/* Dual Site-Model Validation Checklist */}
                <Card>
                  <CardHeader>
                    <div className="flex items-center justify-between gap-2">
                      <CardTitle className="text-sm">
                        Stage 1 — Dual Site-Model Validation
                      </CardTitle>
                      <Badge
                        variant={result.site_validation.overall_valid ? 'success' : 'danger'}
                      >
                        {result.site_validation.overall_valid ? 'Both Valid' : 'Issues Detected'}
                      </Badge>
                    </div>
                    <CardDescription>
                      {result.site_validation.site_name} ({result.site_validation.country}) · Grid
                      import {result.site_validation.grid_import_limit_kw} kW / export{' '}
                      {result.site_validation.grid_export_limit_kw} kW
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    <div className="flex flex-wrap gap-2">
                      <Badge
                        variant={
                          result.site_validation.site_model_v1_valid ? 'success' : 'danger'
                        }
                      >
                        site_model_v1: {result.site_validation.site_model_v1_valid ? 'PASS' : 'FAIL'}
                      </Badge>
                      <Badge
                        variant={
                          result.site_validation.site_validation_valid ? 'success' : 'danger'
                        }
                      >
                        site_validation:{' '}
                        {result.site_validation.site_validation_valid ? 'PASS' : 'FAIL'}
                      </Badge>
                      <Badge variant="neutral">
                        {result.site_validation.asset_count} assets ·{' '}
                        {result.site_validation.building_count} buildings
                      </Badge>
                    </div>

                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Asset</TableHead>
                          <TableHead>Type</TableHead>
                          <TableHead className="text-right">Power (kW)</TableHead>
                          <TableHead className="text-right">Storage (kWh)</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {result.site_validation.assets_summary.map((asset) => (
                          <TableRow key={asset.id}>
                            <TableCell className="font-medium">{asset.name}</TableCell>
                            <TableCell>
                              <Badge variant="outline" size="xs">
                                {asset.asset_type}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-right font-mono">
                              {formatNum(asset.capacity_kw, 1)}
                            </TableCell>
                            <TableCell className="text-right font-mono">
                              {asset.storage_kwh !== null ? formatNum(asset.storage_kwh, 1) : '—'}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>

                    {result.site_validation.issues.length > 0 ? (
                      <div className="space-y-1.5">
                        {result.site_validation.issues.map((issue, idx) => (
                          <Alert
                            key={`${issue.code}-${idx}`}
                            variant={issue.severity === 'error' ? 'danger' : 'warning'}
                          >
                            <AlertTitle>
                              [{issue.validator}] {issue.code} ({issue.target})
                            </AlertTitle>
                            <AlertDescription>{issue.message}</AlertDescription>
                          </Alert>
                        ))}
                      </div>
                    ) : (
                      <Text as="p" size="xs" tone="muted">
                        Zero schema or topology errors across both canonical site validators.
                      </Text>
                    )}
                  </CardContent>
                </Card>

                {/* Forecast Uncertainty & Seasonal-Naive Skill Score */}
                <ChartCard
                  title="Stage 3 — Net-Load Forecast P10 / P50 / P90 vs Actual"
                  description={`RMSE ${formatNum(result.forecast_evaluation.rmse_kw, 2)} kW vs Seasonal-Naive (${result.forecast_evaluation.naive_lag_steps}h lag) ${formatNum(result.forecast_evaluation.naive_rmse_kw, 2)} kW · Skill ${formatNum(result.forecast_evaluation.rmse_skill_score, 3)} · P10–P90 coverage ${formatNum(result.forecast_evaluation.p10_p90_coverage_pct, 1)}%`}
                >
                  <EChartsBase option={forecastChartOption} height={310} />
                </ChartCard>
              </div>

              {/* Baseline vs Candidate Dispatch Overlay */}
              <Card>
                <CardHeader
                  action={
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant={
                          result.dispatch_comparison.all_invariants_ok ? 'success' : 'danger'
                        }
                      >
                        {result.dispatch_comparison.all_invariants_ok
                          ? '0 Constraint Violations'
                          : 'Invariant Violation'}
                      </Badge>
                      <div className="w-64">
                        <Select
                          value={activeCandidate?.strategy_id ?? ''}
                          onValueChange={setSelectedCandidateId}
                        >
                          <SelectTrigger aria-label="Candidate strategy">
                            <SelectValue placeholder="Select candidate strategy" />
                          </SelectTrigger>
                          <SelectContent>
                            {result.dispatch_comparison.candidates.map((cand) => (
                              <SelectItem key={cand.strategy_id} value={cand.strategy_id}>
                                {cand.label}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </div>
                    </div>
                  }
                >
                  <CardTitle className="text-sm">
                    Stage 4 — Baseline vs Candidate Rolling-Horizon Dispatch
                  </CardTitle>
                  <CardDescription>
                    Comparing No-Flexibility Baseline against candidate control strategies with
                    hard SoC, grid limit, and tariff reconciliation checks.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <EChartsBase option={dispatchChartOption} height={330} />

                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Strategy</TableHead>
                        <TableHead className="text-right">Grid Import (kWh)</TableHead>
                        <TableHead className="text-right">Peak Import (kW)</TableHead>
                        <TableHead className="text-right">Self-Cons. (%)</TableHead>
                        <TableHead className="text-right">Imbalance (EUR)</TableHead>
                        <TableHead className="text-right">Tariff Bill (EUR)</TableHead>
                        <TableHead className="text-right">Zero-Export Viol.</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {[
                        result.dispatch_comparison.baseline,
                        ...result.dispatch_comparison.candidates,
                      ].map((row) => (
                        <TableRow key={row.strategy_id}>
                          <TableCell className="font-medium">
                            {row.label}{' '}
                            {row.is_baseline && (
                              <Badge variant="neutral" size="xs">
                                Baseline
                              </Badge>
                            )}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatNum(row.summary.total_grid_import_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatNum(row.summary.peak_import_kw, 1)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatNum(row.summary.self_consumption_pct, 1)}%
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(row.summary.imbalance_cost_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {formatEur(row.summary.tariff_total_bill_eur)}
                          </TableCell>
                          <TableCell className="text-right font-mono">
                            {row.summary.zero_export_violations}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </TabsContent>

            {/* TAB 2: 7-Pillar Scorecard & MCDA Ranking */}
            <TabsContent value="scorecard-mcda" className="space-y-4">
              {/* Top Baseline-Delta KPI Cards */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardHeader className="pb-2">
                    <CardDescription>Top TOPSIS Strategy</CardDescription>
                    <CardTitle className="text-base">{topScenarioId}</CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Badge variant="brand">
                      TOPSIS{' '}
                      {formatNum(
                        result.portfolio_scorecard.mcda_ranking.topsis.closeness_coefficients[
                          topScenarioId
                        ],
                        3,
                      )}
                    </Badge>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <CardDescription>Annual Net Savings vs Baseline</CardDescription>
                    <CardTitle className="font-mono text-lg">
                      {formatEur(
                        topScorecard?.cashflow_reconciliation.annual_net_savings_eur,
                      )}
                      /yr
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Text as="p" size="xs" tone="muted">
                      NPV {formatEur(topScorecard?.financial_summary.npv_eur)} · Annualization{' '}
                      {formatNum(result.portfolio_scorecard.annualization_factor, 2)}×
                    </Text>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <CardDescription>OAT Weight Stability</CardDescription>
                    <CardTitle className="font-mono text-lg">
                      {formatNum(
                        result.portfolio_scorecard.portfolio_summary.top_rank_stability_rate * 100,
                        1,
                      )}
                      %
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Badge
                      variant={
                        result.portfolio_scorecard.portfolio_summary.rank_reversal_detected
                          ? 'warning'
                          : 'success'
                      }
                    >
                      {result.portfolio_scorecard.portfolio_summary.rank_reversal_detected
                        ? 'Rank Reversal Observed'
                        : 'Rank Order Stable'}
                    </Badge>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader className="pb-2">
                    <CardDescription>DigiRES O1–O5 Targets</CardDescription>
                    <CardTitle className="font-mono text-lg">
                      {result.digires_scorecard.targets_met_count} /{' '}
                      {result.digires_scorecard.targets_evaluated_count}
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <Text as="p" size="xs" tone="muted">
                      Pareto frontier:{' '}
                      {result.portfolio_scorecard.portfolio_summary.pareto_frontier.length}{' '}
                      non-dominated
                    </Text>
                  </CardContent>
                </Card>
              </div>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <ChartCard
                  title="MCDA Leaderboard — TOPSIS & Weighted-Sum"
                  description="Normalized multi-criteria closeness score across finance, carbon, peak reduction, and autonomy."
                >
                  <EChartsBase option={topsisChartOption} height={290} />
                </ChartCard>

                <ChartCard
                  title="Pareto Frontier — Annual Savings vs Carbon Abatement"
                  description="Non-dominated trade-off frontier across candidate EMS control strategies."
                >
                  <EChartsBase option={paretoChartOption} height={290} />
                </ChartCard>
              </div>

              {/* DigiRES O1-O5 Objectives Badges */}
              <Card>
                <CardHeader>
                  <CardTitle className="text-sm">
                    Baseline-delta objectives scorecard (
                    {result.digires_scorecard.evaluated_scenario_id ?? topScenarioId})
                  </CardTitle>
                  <CardDescription>
                    Explicit separation of gross flexibility market revenue and avoided
                    behind-the-meter retail cost.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {Object.entries(result.digires_scorecard.objectives).map(([key, obj]) => (
                      <div
                        key={key}
                        className="flex items-center justify-between rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3"
                      >
                        <div className="min-w-0 space-y-0.5">
                          <Text as="p" size="xs" weight="semibold">
                            {obj.objective} · {obj.kpi}
                          </Text>
                          <Text as="p" size="xs" tone="muted">
                            Target {obj.target_delta_pct > 0 ? '+' : ''}
                            {obj.target_delta_pct}% · Actual{' '}
                            {obj.actual_delta_pct !== null
                              ? `${obj.actual_delta_pct > 0 ? '+' : ''}${formatNum(obj.actual_delta_pct, 1)}%`
                              : 'N/A'}
                          </Text>
                        </div>
                        <Badge
                          variant={
                            obj.met === true
                              ? 'success'
                              : obj.met === false
                                ? 'warning'
                                : 'neutral'
                          }
                          size="xs"
                        >
                          {obj.met === true ? 'Met' : obj.met === false ? 'Gap' : 'N/A'}
                        </Badge>
                      </div>
                    ))}
                  </div>
                </CardContent>
              </Card>
            </TabsContent>

            {/* TAB 3: Shareable Study Package & HMAC Replay Verification */}
            <TabsContent value="study-package" className="space-y-4">
              <Card>
                <CardHeader
                  action={
                    <div className="flex flex-wrap gap-2">
                      <Button
                        type="button"
                        onClick={handleVerifyReplay}
                        disabled={verifyingReplay || !token}
                      >
                        {verifyingReplay ? (
                          <>
                            <Spinner size="sm" />
                            Verifying…
                          </>
                        ) : (
                          'Verify Replay & Signature'
                        )}
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() =>
                          triggerFileDownload(
                            `${result.site_validation.site_id}-study-package.json`,
                            JSON.stringify(result.study_package, null, 2),
                            'application/json',
                          )
                        }
                      >
                        Export JSON Package
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        onClick={() =>
                          triggerFileDownload(
                            `${result.site_validation.site_id}-study-brief.md`,
                            buildMarkdownBrief(result),
                            'text/markdown',
                          )
                        }
                      >
                        Export Markdown Brief
                      </Button>
                    </div>
                  }
                >
                  <CardTitle className="text-sm">
                    Stage 6 — Signed Reproducible Study Package
                  </CardTitle>
                  <CardDescription>
                    Canonical SHA-256 study manifest signed with HMAC-SHA256. Replay re-executes
                    the deterministic pipeline and verifies byte-level parity.
                  </CardDescription>
                </CardHeader>

                <CardContent className="space-y-4">
                  {replayError && (
                    <Alert variant="danger">
                      <AlertTitle>Replay verification failed</AlertTitle>
                      <AlertDescription>{replayError}</AlertDescription>
                    </Alert>
                  )}

                  {replayResult && (
                    <Alert
                      variant={
                        replayResult.signature_valid &&
                        replayResult.fingerprint_matches &&
                        replayResult.results_identical
                          ? 'success'
                          : 'danger'
                      }
                    >
                      <AlertTitle>
                        {replayResult.signature_valid &&
                        replayResult.fingerprint_matches &&
                        replayResult.results_identical
                          ? 'Replay Audit Passed (0.0 Numeric Drift)'
                          : 'Replay Audit Detected Tampering or Drift'}
                      </AlertTitle>
                      <AlertDescription className="space-y-2">
                        <div className="flex flex-wrap gap-2 pt-1">
                          <Badge
                            variant={replayResult.signature_valid ? 'success' : 'danger'}
                          >
                            HMAC Signature: {replayResult.signature_valid ? 'VALID' : 'INVALID'}
                          </Badge>
                          <Badge
                            variant={replayResult.fingerprint_matches ? 'success' : 'danger'}
                          >
                            SHA-256 Manifest:{' '}
                            {replayResult.fingerprint_matches ? 'MATCH' : 'MISMATCH'}
                          </Badge>
                          <Badge
                            variant={replayResult.results_identical ? 'success' : 'danger'}
                          >
                            Deterministic KPIs:{' '}
                            {replayResult.results_identical ? 'IDENTICAL' : 'DRIFTED'} (max diff{' '}
                            {replayResult.max_numeric_diff})
                          </Badge>
                        </div>
                        <Text as="p" size="xs">
                          {replayResult.notes.join(' ')}
                        </Text>
                      </AlertDescription>
                    </Alert>
                  )}

                  <CodeBlock
                    language="json"
                    code={JSON.stringify(
                      {
                        package_version: result.study_package.package_version,
                        manifest: result.study_package.manifest,
                        signature_hmac_sha256: result.study_package.signature_hmac_sha256,
                        provenance_summary: result.study_package.provenance_summary,
                      },
                      null,
                      2,
                    )}
                  />
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </>
      )}
    </DashboardPageShell>
  )
}
