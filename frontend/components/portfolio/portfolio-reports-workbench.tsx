'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { useChartTheme } from '@/hooks/use-chart-theme'
import { DashboardPageShell } from '@/components/layout'
import { PortfolioReportsLoading } from '@/components/portfolio/portfolio-reports-loading'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  ChartCard,
  EmptyState,
  Link,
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
  ToggleGroup,
  ToggleGroupItem,
  toast,
  type PageHeaderStat,
} from '@/components/ui'
import {
  BarChart3,
  Battery,
  Building2,
  Download,
  Euro,
  ExternalLink,
  Eye,
  FileBarChart,
  FileCode,
  FileSpreadsheet,
  FileText,
  FlaskConical,
  Leaf,
  RefreshCw,
  Sun,
  Trophy,
} from '@/components/ui/solar-icons'
import {
  downloadReportFile,
  generateReportHtml,
  generateReportJson,
  getPortfolioSummary,
  getWorkspaces,
  type PortfolioEnvironmentRow,
  type PortfolioSummaryResponse,
  type ReportJsonPayload,
  type ReportRolePreset,
  type ReportScope,
  type Workspace,
} from '@/lib/api'

type BenchmarkMetricKey = 'score' | 'cost' | 'self_sufficiency' | 'co2'
type PreviewMode = 'html' | 'structured'

const ALL_ENVIRONMENTS_VALUE = '__all__'
const AUTO_SIMULATION_VALUE = '__auto__'

function formatNumber(value: number | null | undefined, decimals = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

function formatSigned(value: number | null | undefined, decimals = 2, suffix = ''): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const prefix = value > 0 ? '+' : ''
  return `${prefix}${formatNumber(value, decimals)}${suffix}`
}

function triggerBrowserDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function PortfolioReportsWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken

  const [workspaces, setWorkspaces] = useState<Workspace[]>([])
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<number | null>(null)
  const [summary, setSummary] = useState<PortfolioSummaryResponse | null>(null)
  const [reloadKey, setReloadKey] = useState(0)
  const [fetchedKey, setFetchedKey] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const [activeTab, setActiveTab] = useState<string>('portfolio')
  const chartTheme = useChartTheme()
  const [chartMetric, setChartMetric] = useState<BenchmarkMetricKey>('score')

  // Report Builder state (P10)
  const [reportScope, setReportScope] = useState<ReportScope>('environment')
  const [rolePreset, setRolePreset] = useState<ReportRolePreset>('business')
  const [selectedEnvId, setSelectedEnvId] = useState<number | null>(null)
  const [baselineSimId, setBaselineSimId] = useState<string>(AUTO_SIMULATION_VALUE)
  const [candidateSimId, setCandidateSimId] = useState<string>(AUTO_SIMULATION_VALUE)

  const [previewMode, setPreviewMode] = useState<PreviewMode>('html')
  const [previewJson, setPreviewJson] = useState<ReportJsonPayload | null>(null)
  const [previewHtml, setPreviewHtml] = useState<string | null>(null)
  const [generatingPreview, setGeneratingPreview] = useState(false)
  const [downloadingFormat, setDownloadingFormat] = useState<'html' | 'xlsx' | null>(null)
  const [reportError, setReportError] = useState<string | null>(null)

  const iframeRef = useRef<HTMLIFrameElement | null>(null)

  useEffect(() => {
    if (!token) return
    let cancelled = false
    getWorkspaces(token).then(
      (list) => {
        if (!cancelled) setWorkspaces(list)
      },
      () => undefined,
    )
    return () => {
      cancelled = true
    }
  }, [token])

  const requestKey = `${token ?? ''}|${selectedWorkspaceId ?? 'all'}|${reloadKey}`
  const loading = status === 'loading' || (status === 'authenticated' && !!token && fetchedKey !== requestKey)

  const refreshPortfolio = useCallback(() => {
    setError(null)
    setReloadKey((k) => k + 1)
  }, [])

  useEffect(() => {
    if (status !== 'authenticated' || !token) return
    let cancelled = false
    getPortfolioSummary(token, selectedWorkspaceId).then(
      (data) => {
        if (cancelled) return
        setSummary(data)
        setError(null)
        setFetchedKey(requestKey)
        setSelectedEnvId((prev) => {
          if (prev !== null && data.environments.some((e) => e.environment_id === prev)) {
            return prev
          }
          return data.environments[0]?.environment_id ?? null
        })
      },
      (err: unknown) => {
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'Failed to load portfolio summary')
        setFetchedKey(requestKey)
      },
    )
    return () => {
      cancelled = true
    }
  }, [status, token, selectedWorkspaceId, requestKey])

  const selectedEnv: PortfolioEnvironmentRow | null = useMemo(() => {
    if (!summary || selectedEnvId === null) return null
    return summary.environments.find((env) => env.environment_id === selectedEnvId) ?? null
  }, [summary, selectedEnvId])

  const headerStats: PageHeaderStat[] = useMemo(() => {
    if (!summary) return []
    const savingsSublabel =
      summary.fleet_cost_savings_eur !== null
        ? `Saved €${formatNumber(summary.fleet_cost_savings_eur, 0)} vs baselines`
        : 'No baseline deltas yet'
    return [
      {
        label: 'Environments',
        value: summary.environment_count,
        sublabel: `${summary.total_buildings} buildings · ${summary.total_assets} assets`,
        icon: <Building2 />,
        tone: 'blue',
      },
      {
        label: 'Installed PV',
        value: formatNumber(summary.total_pv_kwp, 1),
        unit: 'kWp',
        sublabel: 'Aggregate solar fleet',
        icon: <Sun />,
        tone: 'warning',
      },
      {
        label: 'Installed BESS',
        value: formatNumber(summary.total_bess_kwh, 1),
        unit: 'kWh',
        sublabel: 'Aggregate battery storage',
        icon: <Battery />,
        tone: 'success',
      },
      {
        label: 'Fleet cost',
        value:
          summary.fleet_total_cost_eur !== null
            ? `€${formatNumber(summary.fleet_total_cost_eur, 0)}`
            : '—',
        sublabel: savingsSublabel,
        tone: summary.fleet_cost_savings_eur && summary.fleet_cost_savings_eur > 0 ? 'success' : 'violet',
        icon: <Euro />,
      },
      {
        label: 'Fleet CO2',
        value:
          summary.fleet_co2_kg !== null ? formatNumber(summary.fleet_co2_kg, 0) : '—',
        unit: summary.fleet_co2_kg !== null ? 'kg' : undefined,
        sublabel:
          summary.avg_self_sufficiency_pct !== null
            ? `Avg self-sufficiency ${formatNumber(summary.avg_self_sufficiency_pct, 1)}%`
            : 'Awaiting completed runs',
        icon: <Leaf />,
        tone: 'brand',
      },
    ]
  }, [summary])

  const benchmarkChartOption: EChartsOption = useMemo(() => {
    const envs = summary?.environments ?? []
    const metricConfig: Record<
      BenchmarkMetricKey,
      { label: string; unit: string; color: string; extract: (r: PortfolioEnvironmentRow) => number | null }
    > = {
      score: {
        label: 'TOPSIS Composite Score',
        unit: '0–1',
        color: chartTheme.accent,
        extract: (r) => r.scorecard_composite_score,
      },
      cost: {
        label: 'Total Energy Cost',
        unit: 'EUR',
        color: chartTheme.status.blue,
        extract: (r) => r.total_cost_eur,
      },
      self_sufficiency: {
        label: 'Self-Sufficiency',
        unit: '%',
        color: chartTheme.status.emerald,
        extract: (r) => r.self_sufficiency_pct,
      },
      co2: {
        label: 'CO2 Emissions',
        unit: 'kg CO2',
        color: chartTheme.status.yellow,
        extract: (r) => r.co2_kg,
      },
    }

    const cfg = metricConfig[chartMetric]
    const filtered = envs.filter((env) => cfg.extract(env) !== null)
    const names = filtered.map((env) => env.environment_name)
    const values = filtered.map((env) => cfg.extract(env) ?? 0)

    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
      },
      grid: { left: 48, right: 20, top: 24, bottom: 48, containLabel: true },
      xAxis: {
        type: 'category',
        data: names,
        axisLabel: {
          interval: 0,
          rotate: names.length > 5 ? 20 : 0,
        },
      },
      yAxis: {
        type: 'value',
        name: cfg.unit,
        max: chartMetric === 'score' ? 1 : chartMetric === 'self_sufficiency' ? 100 : undefined,
      },
      series: [
        {
          name: cfg.label,
          type: 'bar',
          barMaxWidth: 44,
          data: values,
          itemStyle: {
            color: cfg.color,
            borderRadius: [6, 6, 0, 0],
          },
        },
      ],
    }
  }, [summary, chartMetric, chartTheme])

  const hasChartData = useMemo(() => {
    const envs = summary?.environments ?? []
    return envs.some((env) => {
      if (chartMetric === 'score') return env.scorecard_composite_score !== null
      if (chartMetric === 'cost') return env.total_cost_eur !== null
      if (chartMetric === 'self_sufficiency') return env.self_sufficiency_pct !== null
      return env.co2_kg !== null
    })
  }, [summary, chartMetric])

  const buildReportRequestBase = useCallback(() => {
    const parsedBase =
      baselineSimId !== AUTO_SIMULATION_VALUE ? Number(baselineSimId) : null
    const parsedCand =
      candidateSimId !== AUTO_SIMULATION_VALUE ? Number(candidateSimId) : null

    return {
      report_scope: reportScope,
      role_preset: rolePreset,
      environment_id: reportScope === 'environment' ? selectedEnvId : null,
      workspace_id: reportScope === 'portfolio' ? selectedWorkspaceId : null,
      baseline_simulation_id:
        reportScope === 'environment' && parsedBase ? parsedBase : null,
      candidate_simulation_id:
        reportScope === 'environment' && parsedCand ? parsedCand : null,
    }
  }, [
    reportScope,
    rolePreset,
    selectedEnvId,
    selectedWorkspaceId,
    baselineSimId,
    candidateSimId,
  ])

  const canGenerateReport =
    reportScope === 'portfolio' ||
    (reportScope === 'environment' && selectedEnvId !== null)

  const handlePreviewReport = useCallback(async () => {
    if (!token || !canGenerateReport) return
    setGeneratingPreview(true)
    setReportError(null)
    try {
      const base = buildReportRequestBase()
      const [jsonData, htmlText] = await Promise.all([
        generateReportJson(token, base),
        generateReportHtml(token, base),
      ])
      setPreviewJson(jsonData)
      setPreviewHtml(htmlText)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to generate report preview'
      setReportError(msg)
      toast.error(msg)
    } finally {
      setGeneratingPreview(false)
    }
  }, [token, canGenerateReport, buildReportRequestBase])

  const handleDownloadReport = useCallback(
    async (format: 'html' | 'xlsx') => {
      if (!token || !canGenerateReport) return
      setDownloadingFormat(format)
      setReportError(null)
      try {
        const { blob, filename } = await downloadReportFile(token, {
          ...buildReportRequestBase(),
          format,
        })
        triggerBrowserDownload(blob, filename)
        toast.success(`Downloaded ${filename}`)
      } catch (err) {
        const msg = err instanceof Error ? err.message : `Failed to export ${format.toUpperCase()} report`
        setReportError(msg)
        toast.error(msg)
      } finally {
        setDownloadingFormat(null)
      }
    },
    [token, canGenerateReport, buildReportRequestBase],
  )

  const handlePrintPdf = useCallback(async () => {
    if (!token || !canGenerateReport) return
    if (previewHtml && iframeRef.current?.contentWindow) {
      iframeRef.current.contentWindow.focus()
      iframeRef.current.contentWindow.print()
      return
    }
    setGeneratingPreview(true)
    setReportError(null)
    try {
      const base = buildReportRequestBase()
      const htmlText = await generateReportHtml(token, base)
      setPreviewHtml(htmlText)
      setPreviewMode('html')
      setTimeout(() => {
        iframeRef.current?.contentWindow?.focus()
        iframeRef.current?.contentWindow?.print()
      }, 250)
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to prepare printable report'
      setReportError(msg)
      toast.error(msg)
    } finally {
      setGeneratingPreview(false)
    }
  }, [token, canGenerateReport, previewHtml, buildReportRequestBase])

  const handleSelectEnvironmentForReport = useCallback((envId: number) => {
    setReportScope('environment')
    setSelectedEnvId(envId)
    setBaselineSimId(AUTO_SIMULATION_VALUE)
    setCandidateSimId(AUTO_SIMULATION_VALUE)
    setPreviewJson(null)
    setPreviewHtml(null)
    setActiveTab('reports')
  }, [])

  if (loading && !summary) {
    return <PortfolioReportsLoading />
  }

  return (
    <DashboardPageShell>
      <Tabs value={activeTab} onValueChange={setActiveTab} className="flex flex-col gap-3">
        <section
          data-slot="page-header-card"
          className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none"
        >
          <PageHeader
            size="sm"
            title="Portfolio & reports"
            description="Benchmark KPIs across workspace environments and export executive or research reports."
            actions={
              <div className="flex flex-wrap items-center gap-2">
                <div className="w-56">
                  <Select
                    value={
                      selectedWorkspaceId !== null
                        ? String(selectedWorkspaceId)
                        : ALL_ENVIRONMENTS_VALUE
                    }
                    onValueChange={(val) => {
                      setSelectedWorkspaceId(
                        val === ALL_ENVIRONMENTS_VALUE ? null : Number(val),
                      )
                      setPreviewJson(null)
                      setPreviewHtml(null)
                    }}
                  >
                    <SelectTrigger aria-label="Select workspace scope">
                      <SelectValue placeholder="All My Environments" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={ALL_ENVIRONMENTS_VALUE}>
                        All My Environments
                      </SelectItem>
                      {workspaces.map((ws) => (
                        <SelectItem key={ws.id} value={String(ws.id)}>
                          {ws.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-8 gap-1.5 rounded-[7px] px-3 text-xs [&_svg]:size-3.5"
                  onClick={refreshPortfolio}
                  disabled={loading}
                >
                  <RefreshCw
                    className={loading ? 'animate-spin' : undefined}
                    aria-hidden="true"
                  />
                  Refresh
                </Button>
              </div>
            }
            stats={headerStats}
          />
          <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
            <TabsList>
              <TabsTrigger value="portfolio" icon={BarChart3}>
                Workspace Portfolio Roll-Up
              </TabsTrigger>
              <TabsTrigger value="reports" icon={FileText}>
                Run &amp; Study Report Builder
              </TabsTrigger>
            </TabsList>
          </div>
        </section>

        {error && (
          <Alert
            variant="danger"
            title="Portfolio summary unavailable"
            description={error}
            action={
              <Button
                variant="outline"
                size="sm"
                onClick={refreshPortfolio}
              >
                Retry
              </Button>
            }
          />
        )}

        {/* ── Tab 1: P14 Workspace Portfolio Roll-Up ─────────────────────── */}
        <TabsContent value="portfolio" className="mt-0 space-y-3">
          {summary?.scorecard && (
            <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
              <CardContent className="flex flex-wrap items-center justify-between gap-4 py-3.5">
                <div className="flex flex-wrap items-center gap-2.5">
                  <Trophy className="size-4 text-(--accent-text)" aria-hidden="true" />
                  <Text size="sm" weight="semibold">
                    MCDA Scorecard Synthesis ({summary.scorecard.method.toUpperCase()})
                  </Text>
                  {summary.scorecard.best_environment_name && (
                    <Badge variant="success" size="sm">
                      #1 {summary.scorecard.best_environment_name}
                    </Badge>
                  )}
                  <Badge variant="neutral" size="sm">
                    Benchmarked: {summary.scorecard.benchmarked_count} / {summary.environment_count}
                  </Badge>
                  <Badge variant="outline" size="sm">
                    Pareto Frontier: {summary.scorecard.pareto_frontier_ids.length}
                  </Badge>
                  <Badge
                    variant={summary.scorecard.rank_reversal_detected ? 'warning' : 'outline'}
                    size="sm"
                  >
                    OAT Stability: {(summary.scorecard.top_rank_stability_rate * 100).toFixed(0)}%
                  </Badge>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setReportScope('portfolio')
                    setActiveTab('reports')
                  }}
                >
                  <FileBarChart className="size-4" aria-hidden="true" />
                  Export Portfolio Report
                </Button>
              </CardContent>
            </Card>
          )}

          <ChartCard
            title="Cross-Environment Benchmark"
            description="Compare completed simulation performance across environments in the selected portfolio scope."
            height={320}
            loading={loading}
            empty={hasChartData ? false : error ? 'The portfolio could not be loaded' : 'Run at least one simulation to compare environments'}
            actions={
              <ToggleGroup
                type="single"
                value={chartMetric}
                onValueChange={(val) => {
                  if (val) setChartMetric(val as BenchmarkMetricKey)
                }}
                size="sm"
              >
                <ToggleGroupItem value="score">Composite</ToggleGroupItem>
                <ToggleGroupItem value="cost">Cost (EUR)</ToggleGroupItem>
                <ToggleGroupItem value="self_sufficiency">Self-Suff. %</ToggleGroupItem>
                <ToggleGroupItem value="co2">CO2 (kg)</ToggleGroupItem>
              </ToggleGroup>
            }
          >
            <EChartsBase option={benchmarkChartOption} height={320} />
          </ChartCard>

          <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
            <CardHeader>
              <CardTitle>Ranked Environments Benchmark</CardTitle>
              <CardDescription>
                Real database inventory counts and latest completed simulation KPIs. Environments without completed simulations display &ldquo;—&rdquo; until run.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {!summary || summary.environments.length === 0 ? (
                <EmptyState
                  variant="dashed"
                  icon={<Building2 aria-hidden="true" />}
                  title={error ? 'The portfolio could not be loaded' : 'No environments in this portfolio'}
                  description={error ? 'Your environments are not lost. Retry in a moment.' : 'Create an environment or choose a different workspace scope to begin benchmarking.'}
                />
              ) : (
                <div className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-16">Rank</TableHead>
                        <TableHead>Environment</TableHead>
                        <TableHead>Assets</TableHead>
                        <TableHead className="text-right">PV / BESS</TableHead>
                        <TableHead>Algorithm</TableHead>
                        <TableHead className="text-right">Cost (EUR)</TableHead>
                        <TableHead className="text-right">Savings</TableHead>
                        <TableHead className="text-right">Self-Suff.</TableHead>
                        <TableHead className="text-right">CO2 (kg)</TableHead>
                        <TableHead className="text-right">Score</TableHead>
                        <TableHead className="text-right">Report</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {summary.environments.map((row) => (
                        <TableRow key={row.environment_id}>
                          <TableCell>
                            {row.rank !== null ? (
                              <Badge
                                variant={row.rank === 1 ? 'success' : 'neutral'}
                                size="sm"
                              >
                                #{row.rank}
                              </Badge>
                            ) : (
                              <Text tone="muted" size="xs">
                                —
                              </Text>
                            )}
                          </TableCell>
                          <TableCell>
                            <div className="flex flex-col">
                              <Link
                                href={`/environments/${row.environment_id}`}
                                className="inline-flex items-center gap-1 font-medium text-(--text-default) hover:text-(--accent-text)"
                              >
                                {row.environment_name}
                                <ExternalLink className="size-3" aria-hidden="true" />
                              </Link>
                              <Text variant="caption" tone="muted">
                                {row.country} · {row.environment_type}
                              </Text>
                            </div>
                          </TableCell>
                          <TableCell className="text-numeric">
                            {row.building_count} bldg / {row.asset_count} asset
                          </TableCell>
                          <TableCell className="text-right text-numeric">
                            {formatNumber(row.installed_pv_kwp, 1)} kWp /{' '}
                            {formatNumber(row.installed_bess_kwh, 1)} kWh
                          </TableCell>
                          <TableCell>
                            {row.latest_algorithm ? (
                              <Badge variant="outline" size="sm">
                                {row.latest_algorithm}
                              </Badge>
                            ) : (
                              <Text tone="muted" size="xs">
                                No runs
                              </Text>
                            )}
                          </TableCell>
                          <TableCell className="text-right text-numeric">
                            {row.total_cost_eur !== null
                              ? `€${formatNumber(row.total_cost_eur, 2)}`
                              : '—'}
                          </TableCell>
                          <TableCell className="text-right text-numeric">
                            {row.cost_savings_eur !== null ? (
                              <span>
                                €{formatNumber(row.cost_savings_eur, 2)}
                                {row.cost_savings_pct !== null
                                  ? ` (${formatSigned(row.cost_savings_pct, 1, '%')})`
                                  : ''}
                              </span>
                            ) : (
                              '—'
                            )}
                          </TableCell>
                          <TableCell className="text-right text-numeric">
                            {row.self_sufficiency_pct !== null
                              ? `${formatNumber(row.self_sufficiency_pct, 1)}%`
                              : '—'}
                          </TableCell>
                          <TableCell className="text-right text-numeric">
                            {formatNumber(row.co2_kg, 1)}
                          </TableCell>
                          <TableCell className="text-right text-numeric font-medium">
                            {row.scorecard_composite_score !== null
                              ? formatNumber(row.scorecard_composite_score, 3)
                              : '—'}
                          </TableCell>
                          <TableCell className="text-right">
                            <Button
                              variant="ghost"
                              size="sm"
                              onClick={() =>
                                handleSelectEnvironmentForReport(row.environment_id)
                              }
                            >
                              <FileText className="size-3.5" aria-hidden="true" />
                              Build
                            </Button>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* ── Tab 2: P10 Run & Study Report Builder ──────────────────────── */}
        <TabsContent value="reports" className="mt-3 space-y-3">
          <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
            <CardHeader>
              <CardTitle>Report Configuration</CardTitle>
              <CardDescription>
                Choose a report scope and role preset, preview in-app, print/save to PDF, or download native multi-sheet Excel (.xlsx).
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-5">
              <div className="grid gap-4 md:grid-cols-2">
                <div className="space-y-2">
                  <Text as="p" size="xs" weight="semibold" tone="soft">
                    Report Scope
                  </Text>
                  <ToggleGroup
                    type="single"
                    value={reportScope}
                    onValueChange={(val) => {
                      if (val === 'environment' || val === 'portfolio') {
                        setReportScope(val)
                        setPreviewJson(null)
                        setPreviewHtml(null)
                      }
                    }}
                  >
                    <ToggleGroupItem value="environment">
                      <Building2 className="size-3.5" aria-hidden="true" />
                      Environment Study
                    </ToggleGroupItem>
                    <ToggleGroupItem value="portfolio">
                      <BarChart3 className="size-3.5" aria-hidden="true" />
                      Workspace Portfolio
                    </ToggleGroupItem>
                  </ToggleGroup>
                </div>

                <div className="space-y-2">
                  <Text as="p" size="xs" weight="semibold" tone="soft">
                    Role Preset
                  </Text>
                  <ToggleGroup
                    type="single"
                    value={rolePreset}
                    onValueChange={(val) => {
                      if (val === 'business' || val === 'research') {
                        setRolePreset(val)
                        setPreviewJson(null)
                        setPreviewHtml(null)
                      }
                    }}
                  >
                    <ToggleGroupItem value="business">
                      <Euro className="size-3.5" aria-hidden="true" />
                      Business Executive
                    </ToggleGroupItem>
                    <ToggleGroupItem value="research">
                      <FlaskConical className="size-3.5" aria-hidden="true" />
                      Research Reproducibility
                    </ToggleGroupItem>
                  </ToggleGroup>
                  <Text as="p" variant="caption" tone="muted" className="block pt-0.5">
                    {rolePreset === 'business'
                      ? 'Executive summary: baseline-delta cost savings, peak reduction, CO2 delta, asset fleet overview, and plain-language takeaways.'
                      : 'Reproducibility card: run IDs, algorithm parameters, full KPI delta matrix, per-step dispatch statistics, and provenance metadata.'}
                  </Text>
                </div>
              </div>

              {reportScope === 'environment' && (
                <div className="grid gap-4 md:grid-cols-3">
                  <div className="space-y-1.5">
                    <Text as="p" size="xs" weight="semibold" tone="soft">
                      Environment
                    </Text>
                    <Select
                      value={selectedEnvId !== null ? String(selectedEnvId) : ''}
                      onValueChange={(val) => {
                        setSelectedEnvId(Number(val))
                        setBaselineSimId(AUTO_SIMULATION_VALUE)
                        setCandidateSimId(AUTO_SIMULATION_VALUE)
                        setPreviewJson(null)
                        setPreviewHtml(null)
                      }}
                    >
                      <SelectTrigger aria-label="Select environment">
                        <SelectValue placeholder="Select an environment" />
                      </SelectTrigger>
                      <SelectContent>
                        {(summary?.environments ?? []).map((env) => (
                          <SelectItem
                            key={env.environment_id}
                            value={String(env.environment_id)}
                          >
                            {env.environment_name} ({env.country})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <Text as="p" size="xs" weight="semibold" tone="soft">
                      Baseline Simulation (Optional)
                    </Text>
                    <Select
                      value={baselineSimId}
                      onValueChange={setBaselineSimId}
                      disabled={!selectedEnv || selectedEnv.simulations.length === 0}
                    >
                      <SelectTrigger aria-label="Select baseline simulation">
                        <SelectValue placeholder="Auto (Rule-Based / Earliest)" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={AUTO_SIMULATION_VALUE}>
                          Auto (Rule-Based / Earliest)
                        </SelectItem>
                        {(selectedEnv?.simulations ?? []).map((sim) => (
                          <SelectItem
                            key={sim.simulation_id}
                            value={String(sim.simulation_id)}
                          >
                            #{sim.simulation_id} · {sim.algorithm} ({sim.strategy_name})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <Text as="p" size="xs" weight="semibold" tone="soft">
                      Candidate Simulation (Optional)
                    </Text>
                    <Select
                      value={candidateSimId}
                      onValueChange={setCandidateSimId}
                      disabled={!selectedEnv || selectedEnv.simulations.length === 0}
                    >
                      <SelectTrigger aria-label="Select candidate simulation">
                        <SelectValue placeholder="Auto (Latest Completed)" />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value={AUTO_SIMULATION_VALUE}>
                          Auto (Latest Completed)
                        </SelectItem>
                        {(selectedEnv?.simulations ?? []).map((sim) => (
                          <SelectItem
                            key={sim.simulation_id}
                            value={String(sim.simulation_id)}
                          >
                            #{sim.simulation_id} · {sim.algorithm} ({sim.strategy_name})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </div>
              )}

              {reportError && (
                <Alert
                  variant="danger"
                  title="Report generation failed"
                  description={reportError}
                />
              )}

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <Button
                  variant="default"
                  size="sm"
                  onClick={() => void handlePreviewReport()}
                  disabled={!canGenerateReport || generatingPreview}
                >
                  {generatingPreview ? (
                    <Spinner size="sm" aria-hidden="true" />
                  ) : (
                    <Eye className="size-4" aria-hidden="true" />
                  )}
                  Preview Report
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleDownloadReport('html')}
                  disabled={!canGenerateReport || downloadingFormat !== null}
                >
                  <FileCode className="size-4" aria-hidden="true" />
                  {downloadingFormat === 'html' ? 'Exporting HTML…' : 'Download HTML'}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handlePrintPdf()}
                  disabled={!canGenerateReport || generatingPreview}
                >
                  <Download className="size-4" aria-hidden="true" />
                  Print / Save PDF
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleDownloadReport('xlsx')}
                  disabled={!canGenerateReport || downloadingFormat !== null}
                >
                  <FileSpreadsheet className="size-4" aria-hidden="true" />
                  {downloadingFormat === 'xlsx'
                    ? 'Exporting Excel…'
                    : 'Download Excel (.xlsx)'}
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
            <CardHeader
              action={
                previewHtml || previewJson ? (
                  <ToggleGroup
                    type="single"
                    size="sm"
                    value={previewMode}
                    onValueChange={(val) => {
                      if (val === 'html' || val === 'structured') setPreviewMode(val)
                    }}
                  >
                    <ToggleGroupItem value="html">HTML Document</ToggleGroupItem>
                    <ToggleGroupItem value="structured">Structured KPIs</ToggleGroupItem>
                  </ToggleGroup>
                ) : undefined
              }
            >
              <CardTitle>Report Preview</CardTitle>
              <CardDescription>
                {previewJson
                  ? `${previewJson.title} · Generated ${previewJson.generated_at}`
                  : 'Click "Preview Report" to inspect the formatted HTML report or structured KPI comparison.'}
              </CardDescription>
            </CardHeader>
            <CardContent>
              {!previewHtml && !previewJson ? (
                <EmptyState
                  variant="dashed"
                  size="compact"
                  icon={<FileText aria-hidden="true" />}
                  title="No report preview generated yet"
                  description="Select your scope and role preset above, then click Preview Report or export directly to HTML / Excel."
                />
              ) : previewMode === 'html' && previewHtml ? (
                <div className="overflow-hidden rounded-lg border border-(--border-default) bg-white">
                  <iframe
                    ref={iframeRef}
                    title="Generated Study Report Preview"
                    srcDoc={previewHtml}
                    sandbox="allow-same-origin"
                    className="h-[680px] w-full border-0"
                  />
                </div>
              ) : previewJson ? (
                <div className="space-y-3">
                  <div className="space-y-2">
                    <Text as="h3" size="sm" weight="semibold">
                      Executive Summary &amp; Key Takeaways
                    </Text>
                    <ul className="list-disc space-y-1 pl-5 text-sm text-(--text-soft)">
                      {previewJson.executive_summary.map((line, index) => (
                        <li key={index}>{line}</li>
                      ))}
                    </ul>
                  </div>

                  <div className="space-y-2">
                    <Text as="h3" size="sm" weight="semibold">
                      KPI Baseline-Delta Comparison
                    </Text>
                    <div className="overflow-x-auto">
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Metric</TableHead>
                            <TableHead className="text-right">Unit</TableHead>
                            <TableHead className="text-right">Baseline</TableHead>
                            <TableHead className="text-right">Candidate</TableHead>
                            <TableHead className="text-right">Delta</TableHead>
                            <TableHead className="text-right">Delta %</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {previewJson.kpi_comparison.map((kpi) => (
                            <TableRow key={kpi.metric}>
                              <TableCell className="font-medium">{kpi.label}</TableCell>
                              <TableCell className="text-right text-(--text-muted)">
                                {kpi.unit}
                              </TableCell>
                              <TableCell className="text-right text-numeric">
                                {formatNumber(kpi.baseline, 2)}
                              </TableCell>
                              <TableCell className="text-right text-numeric font-medium">
                                {formatNumber(kpi.candidate, 2)}
                              </TableCell>
                              <TableCell className="text-right text-numeric">
                                {formatSigned(kpi.delta, 2)}
                              </TableCell>
                              <TableCell className="text-right text-numeric">
                                {formatSigned(kpi.delta_pct, 2, '%')}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  </div>
                </div>
              ) : null}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
