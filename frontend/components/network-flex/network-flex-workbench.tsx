'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { DashboardPageShell } from '@/components/layout'
import { useChartTheme, withAlpha, type ChartTheme } from '@/hooks/use-chart-theme'
import {
  NETWORK_FLEX_DESCRIPTION,
  NETWORK_FLEX_TITLE,
} from '@/components/network-flex/network-flex-loading'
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
  Input,
  NetworkViewIcon,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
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
import { showEnvironmentsFailed } from '@/components/layout/environments-failed'
import {
  computePqFeasibleOperatingRegion,
  createSampleDutchLvAdmmRequest,
  createSampleDutchLvPqForRequest,
  getEnvironments,
  solveNetworkAwareAdmm,
  type Environment,
  type NetworkAdmmOpfResponse,
  type PqFeasibleOperatingRegionResponse,
  type PqVertexRead,
} from '@/lib/api'

const chartFallback = () => (
  <Skeleton className="h-[340px] w-full rounded-(--radius-md)" aria-label="Loading chart" />
)

const EChartsBase = dynamic(
  () => import('@/components/charts/echarts-base').then((m) => ({ default: m.EChartsBase })),
  { ssr: false, loading: chartFallback },
)

const NONE_ENV_VALUE = '__sample_only__'

function formatSigned(value: number, digits = 2): string {
  const rounded = value.toFixed(digits)
  return value > 0 ? `+${rounded}` : rounded
}

function formatSci(value: number): string {
  if (value === 0) return '0.00e+0'
  if (Math.abs(value) < 1e-3 || Math.abs(value) >= 1e4) {
    return value.toExponential(2)
  }
  return value.toFixed(6)
}

function closePolygonLoop(vertices: PqVertexRead[]): [number, number][] {
  if (vertices.length === 0) return []
  const coords = vertices.map((v): [number, number] => [
    Number(v.p_kw.toFixed(3)),
    Number(v.q_kvar.toFixed(3)),
  ])
  coords.push(coords[0])
  return coords
}

function buildPqForOption(data: PqFeasibleOperatingRegionResponse, chartTheme: ChartTheme): EChartsOption {
  const cpCoords = closePolygonLoop(data.copper_plate_for.vertices)
  const netCoords = closePolygonLoop(data.network_aware_for.vertices)

  return {
    animationDuration: 350,
    tooltip: {
      trigger: 'item',
      formatter: (params: unknown) => {
        const rec = params as { seriesName?: string; value?: [number, number] }
        if (!rec.value) return rec.seriesName ?? ''
        return `${rec.seriesName ?? ''}<br/>P<sub>pcc</sub>: <b>${rec.value[0].toFixed(2)} kW</b><br/>Q<sub>pcc</sub>: <b>${rec.value[1].toFixed(2)} kvar</b>`
      },
    },
    legend: {
      top: 4,
      left: 'center',
    },
    grid: {
      left: 64,
      right: 32,
      top: 44,
      bottom: 52,
    },
    xAxis: {
      type: 'value',
      name: 'PCC Active Power P [kW] (+ import / - export)',
      nameLocation: 'middle',
      nameGap: 32,
      splitLine: { show: true },
    },
    yAxis: {
      type: 'value',
      name: 'PCC Reactive Power Q [kvar]',
      nameLocation: 'middle',
      nameGap: 48,
      splitLine: { show: true },
    },
    series: [
      {
        name: 'Copper-Plate Outer Capability (Baseline)',
        type: 'line',
        data: cpCoords,
        symbol: 'circle',
        symbolSize: 4,
        lineStyle: { width: 2, type: 'dashed', color: chartTheme.axisColor },
        itemStyle: { color: chartTheme.axisColor },
        areaStyle: { color: withAlpha(chartTheme.axisColor, 0.12) },
      },
      {
        name: 'Network-Aware LinDistFlow FOR',
        type: 'line',
        data: netCoords,
        symbol: 'circle',
        symbolSize: 5,
        lineStyle: { width: 2.5, color: chartTheme.accent },
        itemStyle: { color: chartTheme.accent },
        areaStyle: { color: withAlpha(chartTheme.accent, 0.2) },
      },
    ],
  }
}

function buildVoltageComparisonOption(data: NetworkAdmmOpfResponse, chartTheme: ChartTheme): EChartsOption {
  const nonSlackBuses = Object.keys(data.network_aware.bus_voltages_pu).filter(
    (busId) => busId !== 'B0_PCC' && busId !== 'B0',
  )
  const focusBus = nonSlackBuses[nonSlackBuses.length - 1] ?? Object.keys(data.network_aware.bus_voltages_pu)[0]
  const midBus = nonSlackBuses.length >= 2 ? nonSlackBuses[nonSlackBuses.length - 2] : null

  const netEnd = focusBus ? (data.network_aware.bus_voltages_pu[focusBus] ?? []) : []
  const cpEnd = focusBus ? (data.copper_plate_baseline.bus_voltages_pu[focusBus] ?? []) : []
  const netMid = midBus ? (data.network_aware.bus_voltages_pu[midBus] ?? []) : []
  const cpMid = midBus ? (data.copper_plate_baseline.bus_voltages_pu[midBus] ?? []) : []

  const hours = netEnd.map((_, idx) => `H${String(idx).padStart(2, '0')}`)

  const series: EChartsOption['series'] = [
    {
      name: `${focusBus} Copper-Plate Baseline`,
      type: 'line',
      data: cpEnd.map((v) => Number(v.toFixed(4))),
      lineStyle: { width: 2, type: 'dashed', color: chartTheme.danger },
      itemStyle: { color: chartTheme.danger },
      symbol: 'none',
    },
    {
      name: `${focusBus} Network-Aware ADMM`,
      type: 'line',
      data: netEnd.map((v) => Number(v.toFixed(4))),
      lineStyle: { width: 2.5, color: chartTheme.accent },
      itemStyle: { color: chartTheme.accent },
      symbol: 'none',
      markLine: {
        silent: true,
        symbol: 'none',
        lineStyle: { type: 'dotted', width: 1.5, color: chartTheme.warning },
        data: [
          { yAxis: 1.1, name: 'EN 50160 Upper (1.10 p.u.)' },
          { yAxis: 0.9, name: 'EN 50160 Lower (0.90 p.u.)' },
        ],
      },
    },
  ]

  if (midBus && cpMid.length > 0 && netMid.length > 0) {
    series.push(
      {
        name: `${midBus} Copper-Plate Baseline`,
        type: 'line',
        data: cpMid.map((v) => Number(v.toFixed(4))),
        lineStyle: { width: 1.5, type: 'dashed', color: chartTheme.status.orange },
        itemStyle: { color: chartTheme.status.orange },
        symbol: 'none',
      },
      {
        name: `${midBus} Network-Aware ADMM`,
        type: 'line',
        data: netMid.map((v) => Number(v.toFixed(4))),
        lineStyle: { width: 2, color: chartTheme.info },
        itemStyle: { color: chartTheme.info },
        symbol: 'none',
      },
    )
  }

  return {
    animationDuration: 350,
    tooltip: { trigger: 'axis' },
    legend: { top: 4, left: 'center' },
    grid: { left: 58, right: 24, top: 52, bottom: 36 },
    xAxis: { type: 'category', data: hours },
    yAxis: {
      type: 'value',
      name: 'Bus Voltage [p.u.]',
      min: (value: { min: number }) => Math.min(0.88, Math.floor(value.min * 100) / 100 - 0.01),
      max: (value: { max: number }) => Math.max(1.12, Math.ceil(value.max * 100) / 100 + 0.01),
    },
    series,
  }
}

function buildConvergenceOption(data: NetworkAdmmOpfResponse, chartTheme: ChartTheme): EChartsOption {
  const iters = data.primal_residual_history.map((_, idx) => idx + 1)
  const clampLog = (val: number) => Math.max(1e-12, val)

  return {
    animationDuration: 350,
    tooltip: { trigger: 'axis' },
    legend: { top: 4, left: 'center' },
    grid: { left: 64, right: 24, top: 44, bottom: 40 },
    xAxis: {
      type: 'category',
      name: 'ADMM Iteration',
      nameLocation: 'middle',
      nameGap: 26,
      data: iters,
    },
    yAxis: {
      type: 'log',
      name: 'Residual Norm (log10)',
      min: 1e-7,
    },
    series: [
      {
        name: 'Primal Residual ||r||_2',
        type: 'line',
        data: data.primal_residual_history.map(clampLog),
        symbol: 'none',
        lineStyle: { width: 2, color: chartTheme.accent },
        itemStyle: { color: chartTheme.accent },
      },
      {
        name: 'Dual Residual ||s||_2',
        type: 'line',
        data: data.dual_residual_history.map(clampLog),
        symbol: 'none',
        lineStyle: { width: 2, color: chartTheme.info },
        itemStyle: { color: chartTheme.info },
      },
    ],
  }
}

export function NetworkFlexWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<'pq-for' | 'admm-opf'>('pq-for')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>(NONE_ENV_VALUE)
  const [pccOverrideKva, setPccOverrideKva] = useState<string>('')
  const [nDirections, setNDirections] = useState<string>('36')
  const [maxIter, setMaxIter] = useState<string>('300')
  const [overRelaxation, setOverRelaxation] = useState<string>('1.6')

  const [forResult, setForResult] = useState<PqFeasibleOperatingRegionResponse | null>(null)
  const [admmResult, setAdmmResult] = useState<NetworkAdmmOpfResponse | null>(null)
  const [loadingFor, setLoadingFor] = useState(false)
  const [loadingAdmm, setLoadingAdmm] = useState(false)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  // Track active request ids so StrictMode remounts or rapid clicks never write stale results
  const forReqIdRef = useRef(0)
  const admmReqIdRef = useRef(0)

  // Load DB environments for optional LEC/asset hydration
  useEffect(() => {
    if (!token) return
    let cancelled = false
    void getEnvironments(token)
      .then((envs) => {
        if (!cancelled) setEnvironments(envs)
      })
      .catch(() => {
        if (!cancelled) showEnvironmentsFailed()
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const parsedEnvId = useMemo(
    () => (selectedEnvId === NONE_ENV_VALUE ? null : Number(selectedEnvId)),
    [selectedEnvId],
  )

  const parsedPccOverride = useMemo((): number | null | undefined => {
    const trimmed = pccOverrideKva.trim()
    if (trimmed.length === 0) {
      // Omit pcc_s_max_kva when an environment is selected so backend hydrates LEC capacity;
      // use preset default when running standalone sample.
      return parsedEnvId !== null ? null : undefined
    }
    const parsed = Number(trimmed)
    return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
  }, [pccOverrideKva, parsedEnvId])

  const runPqFor = useCallback(async () => {
    if (!token) return
    const reqId = ++forReqIdRef.current
    setLoadingFor(true)
    setErrorMessage(null)
    try {
      const payload = createSampleDutchLvPqForRequest({
        environmentId: parsedEnvId,
        pccSmaxKva: parsedPccOverride,
        nDirections: Number(nDirections) || 36,
      })
      const response = await computePqFeasibleOperatingRegion(token, payload)
      if (forReqIdRef.current === reqId) {
        setForResult(response)
      }
    } catch (err) {
      if (forReqIdRef.current === reqId) {
        setErrorMessage(
          err instanceof Error ? err.message : 'Failed to compute P-Q Feasible Operating Region',
        )
      }
    } finally {
      if (forReqIdRef.current === reqId) {
        setLoadingFor(false)
      }
    }
  }, [token, parsedEnvId, parsedPccOverride, nDirections])

  const runAdmmOpf = useCallback(async () => {
    if (!token) return
    const reqId = ++admmReqIdRef.current
    setLoadingAdmm(true)
    setErrorMessage(null)
    try {
      const payload = createSampleDutchLvAdmmRequest({
        environmentId: parsedEnvId,
        pccSmaxKva: parsedPccOverride,
        maxIter: Number(maxIter) || 300,
        overRelaxationAlpha: Number(overRelaxation) || 1.6,
      })
      const response = await solveNetworkAwareAdmm(token, payload)
      if (admmReqIdRef.current === reqId) {
        setAdmmResult(response)
      }
    } catch (err) {
      if (admmReqIdRef.current === reqId) {
        setErrorMessage(
          err instanceof Error ? err.message : 'Failed to run Network-Aware LinDistFlow ADMM',
        )
      }
    } finally {
      if (admmReqIdRef.current === reqId) {
        setLoadingAdmm(false)
      }
    }
  }, [token, parsedEnvId, parsedPccOverride, maxIter, overRelaxation])

  // Initial StrictMode-safe bootstrap of the active tab once token is available.
  // Loading state during initial bootstrap is derived declaratively so no
  // synchronous setState runs inside the effect body.
  useEffect(() => {
    if (!token || errorMessage !== null) return
    let cancelled = false

    if (activeTab === 'pq-for' && forResult === null) {
      const reqId = ++forReqIdRef.current
      const payload = createSampleDutchLvPqForRequest({
        environmentId: null,
        nDirections: 36,
      })
      void computePqFeasibleOperatingRegion(token, payload)
        .then((res) => {
          if (!cancelled && forReqIdRef.current === reqId) {
            setForResult(res)
          }
        })
        .catch((err: unknown) => {
          if (!cancelled && forReqIdRef.current === reqId) {
            setErrorMessage(
              err instanceof Error
                ? err.message
                : 'Failed to compute P-Q Feasible Operating Region',
            )
          }
        })
    } else if (activeTab === 'admm-opf' && admmResult === null) {
      const reqId = ++admmReqIdRef.current
      const payload = createSampleDutchLvAdmmRequest({
        environmentId: null,
        maxIter: 300,
        overRelaxationAlpha: 1.6,
      })
      void solveNetworkAwareAdmm(token, payload)
        .then((res) => {
          if (!cancelled && admmReqIdRef.current === reqId) {
            setAdmmResult(res)
          }
        })
        .catch((err: unknown) => {
          if (!cancelled && admmReqIdRef.current === reqId) {
            setErrorMessage(
              err instanceof Error
                ? err.message
                : 'Failed to run Network-Aware LinDistFlow ADMM',
            )
          }
        })
    }

    return () => {
      cancelled = true
    }
  }, [activeTab, token, forResult, admmResult, errorMessage])

  const isLoadingFor =
    loadingFor || (Boolean(token) && activeTab === 'pq-for' && forResult === null && errorMessage === null)
  const isLoadingAdmm =
    loadingAdmm || (Boolean(token) && activeTab === 'admm-opf' && admmResult === null && errorMessage === null)

  const handleLoadSamplePreset = useCallback(() => {
    setSelectedEnvId(NONE_ENV_VALUE)
    setPccOverrideKva('')
    setNDirections('36')
    setMaxIter('300')
    setOverRelaxation('1.6')
    setErrorMessage(null)
    setForResult(null)
    setAdmmResult(null)
  }, [])

  const pqChartOption = useMemo(
    () => (forResult ? buildPqForOption(forResult, chartTheme) : null),
    [forResult, chartTheme],
  )
  const voltageChartOption = useMemo(
    () => (admmResult ? buildVoltageComparisonOption(admmResult, chartTheme) : null),
    [admmResult, chartTheme],
  )
  const convergenceChartOption = useMemo(
    () => (admmResult ? buildConvergenceOption(admmResult, chartTheme) : null),
    [admmResult, chartTheme],
  )

  const activeDataSource =
    activeTab === 'pq-for' ? forResult?.data_source : admmResult?.data_source
  const activeHydrationNotes =
    activeTab === 'pq-for'
      ? (forResult?.hydration_notes ?? [])
      : (admmResult?.hydration_notes ?? [])

  return (
    <DashboardPageShell
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          title={NETWORK_FLEX_TITLE}
          description={NETWORK_FLEX_DESCRIPTION}
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="info" size="sm">
                Sample scenario (labelled)
              </Badge>
              {activeDataSource === 'database_environment_with_user_feeder' ? (
                <Badge variant="success" size="sm">
                  DB Environment Hydrated
                </Badge>
              ) : (
                <Badge variant="warning" size="sm">
                  Sample: 4-bus Dutch 400 V LV LEC
                </Badge>
              )}
            </div>
          }
        />
      }
    >
      {/* Controls & DB Environment Hydration Strip */}
      <Card>
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <NetworkViewIcon className="size-4 text-(--accent-text)" aria-hidden="true" />
                Feeder Scenario & Database Hydration
              </CardTitle>
              <CardDescription>
                Select a database environment to hydrate real LEC transformer capacity and DER
                inventory, or run the labelled 4-bus Dutch 400 V radial LV sample preset.
              </CardDescription>
            </div>
            <Button type="button" variant="outline" size="sm" onClick={handleLoadSamplePreset}>
              Reset Sample Preset
            </Button>
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="grid gap-3 md:grid-cols-4">
            <div className="flex flex-col gap-1.5">
              <Text as="span" size="xs" weight="medium" tone="soft">
                Database Environment (Optional)
              </Text>
              <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                <SelectTrigger aria-label="Select environment">
                  <SelectValue placeholder="Sample preset only" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value={NONE_ENV_VALUE}>
                    Sample preset (4-bus Dutch 400 V LV)
                  </SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="flex flex-col gap-1.5">
              <Text as="span" size="xs" weight="medium" tone="soft">
                PCC Rating Override [kVA]
              </Text>
              <Input
                type="number"
                min={5}
                step={5}
                value={pccOverrideKva}
                onChange={(e) => setPccOverrideKva(e.target.value)}
                placeholder={
                  parsedEnvId !== null ? 'Hydrate from DB LEC' : 'Preset default (65 / 75)'
                }
                aria-label="PCC rating override in kVA"
              />
            </div>

            {activeTab === 'pq-for' ? (
              <div className="flex flex-col gap-1.5">
                <Text as="span" size="xs" weight="medium" tone="soft">
                  Directional LP Sweep
                </Text>
                <Select value={nDirections} onValueChange={setNDirections}>
                  <SelectTrigger aria-label="Select sweep directions">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="16">16 directions</SelectItem>
                    <SelectItem value="24">24 directions</SelectItem>
                    <SelectItem value="36">36 directions (default)</SelectItem>
                    <SelectItem value="48">48 directions</SelectItem>
                    <SelectItem value="72">72 directions</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            ) : (
              <div className="flex flex-col gap-1.5">
                <Text as="span" size="xs" weight="medium" tone="soft">
                  ADMM Over-Relaxation &alpha; / Max Iter
                </Text>
                <div className="grid grid-cols-2 gap-2">
                  <Select value={overRelaxation} onValueChange={setOverRelaxation}>
                    <SelectTrigger aria-label="Select over-relaxation alpha">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="1.2">&alpha; = 1.2</SelectItem>
                      <SelectItem value="1.6">&alpha; = 1.6</SelectItem>
                      <SelectItem value="1.8">&alpha; = 1.8</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select value={maxIter} onValueChange={setMaxIter}>
                    <SelectTrigger aria-label="Select max iterations">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="150">150 iter</SelectItem>
                      <SelectItem value="300">300 iter</SelectItem>
                      <SelectItem value="600">600 iter</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>
            )}

            <div className="flex items-end">
              <Button
                type="button"
                className="w-full"
                disabled={!token || isLoadingFor || isLoadingAdmm}
                onClick={activeTab === 'pq-for' ? () => void runPqFor() : () => void runAdmmOpf()}
              >
                {isLoadingFor || isLoadingAdmm ? (
                  <span className="flex items-center gap-2">
                    <Spinner size="sm" />
                    Solving...
                  </span>
                ) : activeTab === 'pq-for' ? (
                  'Compute P-Q FOR'
                ) : (
                  'Run LinDistFlow ADMM'
                )}
              </Button>
            </div>
          </div>

          {activeHydrationNotes.length > 0 && (
            <div className="rounded-(--radius-lg) border border-(--border-subtle) bg-(--surface-subtle) px-3 py-2">
              <Text as="p" size="xs" weight="medium" tone="soft">
                Hydration & Provenance Notes
              </Text>
              <ul className="mt-1 flex flex-col gap-0.5 text-xs text-(--text-muted)">
                {activeHydrationNotes.map((note, idx) => (
                  <li key={idx}>&bull; {note}</li>
                ))}
              </ul>
            </div>
          )}
        </CardContent>
      </Card>

      {errorMessage && (
        <Alert variant="danger" aria-live="assertive">
          <AlertTitle>Computation error</AlertTitle>
          <AlertDescription>{errorMessage}</AlertDescription>
        </Alert>
      )}

      {/* Main Two-Tab Workbench */}
      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as 'pq-for' | 'admm-opf')}
      >
        <TabsList>
          <TabsTrigger value="pq-for">TSO-DSO P-Q Feasible Operating Region</TabsTrigger>
          <TabsTrigger value="admm-opf">Privacy-Preserving LinDistFlow ADMM</TabsTrigger>
        </TabsList>

        {/* Tab 1: TSO-DSO P-Q FOR */}
        <TabsContent value="pq-for" className="mt-4 flex flex-col gap-4">
          {forResult ? (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="FOR Area Shrink vs Copper-Plate"
                      value={`${forResult.baseline_delta.for_area_shrink_pct.toFixed(1)}%`}
                      sublabel={`${forResult.baseline_delta.network_aware_area_kva2.toFixed(0)} vs ${forResult.baseline_delta.copper_plate_area_kva2.toFixed(0)} kVA²`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Active Export / Import Delta"
                      value={`${formatSigned(forResult.baseline_delta.active_export_headroom_delta_kw, 1)} / ${formatSigned(forResult.baseline_delta.active_import_headroom_delta_kw, 1)}`}
                      unit="kW"
                      sublabel="Network-aware vs copper-plate headroom"
                      tone="yellow"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Reactive Cap / Ind Delta"
                      value={`${formatSigned(forResult.baseline_delta.reactive_capacitive_delta_kvar, 1)} / ${formatSigned(forResult.baseline_delta.reactive_inductive_delta_kvar, 1)}`}
                      unit="kvar"
                      sublabel="PCC reactive capability impact"
                      tone="violet"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="flex flex-col justify-between gap-2 pt-4">
                    <Text as="span" size="xs" weight="medium" tone="soft">
                      EN 50160 & Thermal Verification
                    </Text>
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant={
                          forResult.network_aware_for.all_vertices_feasible ? 'success' : 'danger'
                        }
                        size="sm"
                      >
                        {forResult.network_aware_for.all_vertices_feasible
                          ? 'All Vertices EN 50160 Valid'
                          : 'Feasibility Warning'}
                      </Badge>
                      <Badge variant="neutral" size="sm">
                        {forResult.network_aware_for.vertex_count} Hull Vertices
                      </Badge>
                    </div>
                    <Text as="span" size="xs" tone="muted">
                      PCC cap: {forResult.hydrated_pcc_s_max_kva.toFixed(1)} kVA (16-gon inscribed)
                    </Text>
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-5">
                <Card className="lg:col-span-3">
                  <CardHeader>
                    <CardTitle className="text-base">
                      TSO-DSO PCC P-Q Feasible Operating Region Overlay
                    </CardTitle>
                    <CardDescription>
                      Closed CCW convex-hull comparison between unconstrained Copper-Plate
                      capability and exact LinDistFlow network-aware FOR.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    {pqChartOption && (
                      <EChartsBase option={pqChartOption} height={360} loading={isLoadingFor} />
                    )}
                  </CardContent>
                </Card>

                <Card className="lg:col-span-2">
                  <CardHeader>
                    <CardTitle className="text-base">Binding Buses & Feeder Branches</CardTitle>
                    <CardDescription>
                      Active EN 50160 voltage limits and thermal bottlenecks shrinking the TSO-DSO
                      capability boundary.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-4">
                    <div>
                      <Text as="p" size="xs" weight="semibold" tone="soft" className="mb-2">
                        Binding Voltage Buses
                      </Text>
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Bus</TableHead>
                            <TableHead>Bound</TableHead>
                            <TableHead className="text-right">V Min / Max</TableHead>
                            <TableHead className="text-right">Dirs</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {forResult.baseline_delta.binding_buses.length === 0 ? (
                            <TableRow>
                              <TableCell colSpan={4}>
                                <Text as="span" size="xs" tone="muted">
                                  No voltage bounds active across sweep.
                                </Text>
                              </TableCell>
                            </TableRow>
                          ) : (
                            forResult.baseline_delta.binding_buses.map((bus) => (
                              <TableRow key={bus.bus_id}>
                                <TableCell className="font-medium">{bus.bus_id}</TableCell>
                                <TableCell>
                                  <Badge variant="warning" size="xs">
                                    {bus.bound_hit}
                                  </Badge>
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {bus.min_voltage_pu.toFixed(3)} / {bus.max_voltage_pu.toFixed(3)}
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {bus.binding_directions}
                                </TableCell>
                              </TableRow>
                            ))
                          )}
                        </TableBody>
                      </Table>
                    </div>

                    <div>
                      <Text as="p" size="xs" weight="semibold" tone="soft" className="mb-2">
                        Binding Thermal Branches
                      </Text>
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Branch</TableHead>
                            <TableHead className="text-right">Peak Loading</TableHead>
                            <TableHead className="text-right">Dirs</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {forResult.baseline_delta.binding_branches.length === 0 ? (
                            <TableRow>
                              <TableCell colSpan={3}>
                                <Text as="span" size="xs" tone="muted">
                                  No branch thermal bottlenecks active.
                                </Text>
                              </TableCell>
                            </TableRow>
                          ) : (
                            forResult.baseline_delta.binding_branches.map((br) => (
                              <TableRow key={br.branch_id}>
                                <TableCell className="font-medium">{br.branch_id}</TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {br.max_loading_pct.toFixed(1)}%
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {br.binding_directions}
                                </TableCell>
                              </TableRow>
                            ))
                          )}
                        </TableBody>
                      </Table>
                    </div>
                  </CardContent>
                </Card>
              </div>
            </>
          ) : (
            <Card>
              <CardContent className="flex h-64 items-center justify-center">
                {isLoadingFor ? (
                  <div className="flex items-center gap-2">
                    <Spinner />
                    <Text as="span" size="sm" tone="muted">
                      Computing TSO-DSO P-Q Feasible Operating Region...
                    </Text>
                  </div>
                ) : (
                  <Text as="span" size="sm" tone="muted">
                    Click &ldquo;Compute P-Q FOR&rdquo; to evaluate Copper-Plate vs Network-Aware
                    flexibility polygons.
                  </Text>
                )}
              </CardContent>
            </Card>
          )}
        </TabsContent>

        {/* Tab 2: Privacy-Preserving LinDistFlow ADMM */}
        <TabsContent value="admm-opf" className="mt-4 flex flex-col gap-4">
          {admmResult ? (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Voltage Violations Eliminated"
                      value={String(admmResult.baseline_delta.voltage_violations_eliminated)}
                      sublabel={`Copper-plate: ${admmResult.copper_plate_baseline.voltage_violations} → ADMM: ${admmResult.network_aware.voltage_violations}`}
                      tone="success"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Thermal Violations Eliminated"
                      value={String(admmResult.baseline_delta.thermal_violations_eliminated)}
                      sublabel={`Copper-plate: ${admmResult.copper_plate_baseline.thermal_violations} → ADMM: ${admmResult.network_aware.thermal_violations}`}
                      tone="success"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Centralized OPF Rel. Gap"
                      value={formatSci(admmResult.centralized_reference.admm_vs_centralized_rel_gap)}
                      sublabel={`Converged in ${admmResult.iterations} iter (rho=${admmResult.final_rho.toFixed(2)})`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Network Feasibility Cost Delta"
                      value={formatSigned(
                        admmResult.baseline_delta.network_feasibility_cost_delta_eur,
                        2,
                      )}
                      unit="EUR"
                      sublabel={`ADMM ${admmResult.network_aware.total_cost_eur.toFixed(2)} vs CP ${admmResult.copper_plate_baseline.total_cost_eur.toFixed(2)} EUR`}
                      tone="yellow"
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">
                      Nodal Bus Voltage Profile (Copper-Plate vs Network-Aware ADMM)
                    </CardTitle>
                    <CardDescription>
                      Copper-plate breaches EN 50160 (max{' '}
                      {admmResult.copper_plate_baseline.v_max_pu.toFixed(3)} p.u.); network-aware
                      ADMM stays inside [{admmResult.network_aware.v_min_pu.toFixed(3)},{' '}
                      {admmResult.network_aware.v_max_pu.toFixed(3)}] p.u.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    {voltageChartOption && (
                      <EChartsBase option={voltageChartOption} height={320} loading={isLoadingAdmm} />
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">
                      ADMM Primal & Dual Residual Convergence
                    </CardTitle>
                    <CardDescription>
                      Log-scale consensus residual norms with Boyd adaptive &rho; balancing and
                      over-relaxation.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    {convergenceChartOption && (
                      <EChartsBase
                        option={convergenceChartOption}
                        height={320}
                        loading={isLoadingAdmm}
                      />
                    )}
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">
                      Privacy Audit & Centralized Reference Parity
                    </CardTitle>
                    <CardDescription>
                      Verifies building subproblems share only net exchange vectors (P, Q) with the
                      feeder coordinator.
                    </CardDescription>
                  </CardHeader>
                  <CardContent className="flex flex-col gap-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant={
                          !admmResult.privacy_audit.coordinator_accesses_private_profiles
                            ? 'success'
                            : 'danger'
                        }
                        size="sm"
                      >
                        {!admmResult.privacy_audit.coordinator_accesses_private_profiles
                          ? 'Zero Private Profiles Shared'
                          : 'Privacy Violation'}
                      </Badge>
                      <Badge
                        variant={
                          admmResult.centralized_reference.admm_vs_centralized_rel_gap < 1e-4
                            ? 'success'
                            : 'warning'
                        }
                        size="sm"
                      >
                        OPF Gap{' '}
                        {admmResult.centralized_reference.admm_vs_centralized_rel_gap < 1e-4
                          ? '< 1e-4 Verified'
                          : 'Above Threshold'}
                      </Badge>
                      <Badge
                        variant={admmResult.network_aware.all_inverters_feasible ? 'success' : 'danger'}
                        size="sm"
                      >
                        {admmResult.network_aware.all_inverters_feasible
                          ? 'Inverter 16-gon Feasible'
                          : 'Inverter Exceedance'}
                      </Badge>
                    </div>

                    <div className="grid gap-3 sm:grid-cols-2">
                      <div className="rounded-(--radius-lg) border border-(--border-subtle) p-3">
                        <Text as="p" size="xs" weight="semibold" tone="soft">
                          Shared With Coordinator
                        </Text>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {admmResult.privacy_audit.shared_fields.map((field) => (
                            <Badge key={field} variant="info" size="xs">
                              {field}
                            </Badge>
                          ))}
                        </div>
                      </div>
                      <div className="rounded-(--radius-lg) border border-(--border-subtle) p-3">
                        <Text as="p" size="xs" weight="semibold" tone="soft">
                          Retained Privately in Building
                        </Text>
                        <div className="mt-2 flex flex-wrap gap-1.5">
                          {admmResult.privacy_audit.private_fields_retained_locally.map((field) => (
                            <Badge key={field} variant="neutral" size="xs">
                              {field}
                            </Badge>
                          ))}
                        </div>
                      </div>
                    </div>
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">
                      Feeder Branch Loading & Shadow Prices
                    </CardTitle>
                    <CardDescription>
                      Peak branch utilization (%) comparing Copper-Plate against Network-Aware ADMM.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Branch</TableHead>
                          <TableHead className="text-right">Copper-Plate Peak</TableHead>
                          <TableHead className="text-right">Network-Aware Peak</TableHead>
                          <TableHead className="text-right">Max Shadow Price</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {Object.keys(admmResult.network_aware.branch_peak_loading_pct).map(
                          (branchId) => {
                            const cpPeak =
                              admmResult.copper_plate_baseline.branch_peak_loading_pct[branchId] ??
                              0
                            const netPeak =
                              admmResult.network_aware.branch_peak_loading_pct[branchId] ?? 0
                            const shadowSeries =
                              admmResult.network_aware.branch_congestion_shadow_price_eur_per_kvah[
                                branchId
                              ] ?? []
                            const maxShadow =
                              shadowSeries.length > 0 ? Math.max(...shadowSeries) : 0
                            return (
                              <TableRow key={branchId}>
                                <TableCell className="font-medium">{branchId}</TableCell>
                                <TableCell className="text-right tabular-nums">
                                  <Badge variant={cpPeak > 100 ? 'danger' : 'neutral'} size="xs">
                                    {cpPeak.toFixed(1)}%
                                  </Badge>
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  <Badge variant="success" size="xs">
                                    {netPeak.toFixed(1)}%
                                  </Badge>
                                </TableCell>
                                <TableCell className="text-right tabular-nums">
                                  {maxShadow.toFixed(4)} EUR/kVAh
                                </TableCell>
                              </TableRow>
                            )
                          },
                        )}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              </div>
            </>
          ) : (
            <Card>
              <CardContent className="flex h-64 items-center justify-center">
                {isLoadingAdmm ? (
                  <div className="flex items-center gap-2">
                    <Spinner />
                    <Text as="span" size="sm" tone="muted">
                      Running Privacy-Preserving LinDistFlow ADMM...
                    </Text>
                  </div>
                ) : (
                  <Text as="span" size="sm" tone="muted">
                    Click &ldquo;Run LinDistFlow ADMM&rdquo; to compare Copper-Plate vs
                    Network-Aware ADMM coordination.
                  </Text>
                )}
              </CardContent>
            </Card>
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
