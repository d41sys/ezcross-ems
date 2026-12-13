'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout/dashboard-page-shell'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  BoltWorkbenchIcon,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardStat,
  CardTitle,
  ChartCard,
  CheckWorkbenchIcon,
  CompareRunsIcon,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  MonitoringWorkbenchIcon,
  PageHeader,
  Progress,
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
  WarningWorkbenchIcon,
} from '@/components/ui'
import { useChartTheme } from '@/hooks/use-chart-theme'
import {
  getEnvironments,
  runMtu15MinImpact,
  runNcDrAudit,
  type CblMethodId,
  type Environment,
  type GamingRiskTier,
  type Mtu15MinImpactResponse,
  type MtuPresetId,
  type NcDrAuditResponse,
  type NcDrPresetId,
} from '@/lib/api'

const NC_DR_PRESETS: ReadonlyArray<{
  id: NcDrPresetId
  shortLabel: string
  label: string
  country: string
  hint: string
}> = [
  {
    id: 'clean_weather_shift_nl',
    shortLabel: 'Clean Weather Shift',
    label: 'Clean Cold-Snap Weather Shift (NL)',
    country: 'NL',
    hint: 'Legitimate winter cold snap — expected low gaming risk',
  },
  {
    id: 'pre_event_sandbagging_30pct',
    shortLabel: 'Pre-Event +30% Sandbagging',
    label: 'Pre-Event +30% Sandbagging Inflation',
    country: 'NL',
    hint: 'Adversarial pre-event inflation — triggers high risk & unearned payout',
  },
  {
    id: 'high_rebound_ev_depot_se',
    shortLabel: 'High-Rebound EV Depot',
    label: 'High-Rebound EV Depot Snapback (SE)',
    country: 'SE',
    hint: 'Moderate pre-conditioning with heavy post-event EV catch-up',
  },
]

const MTU_PRESETS: ReadonlyArray<{
  id: MtuPresetId
  shortLabel: string
  label: string
  country: string
  defaultCapTariff: string
}> = [
  {
    id: 'nl_solar_ramp_negative_prices',
    shortLabel: 'NL Solar Ramp & Negative Prices',
    label: 'NL Solar Ramp & Negative 15-Min Prices',
    country: 'NL',
    defaultCapTariff: '2.8',
  },
  {
    id: 'be_capacity_peak_15min',
    shortLabel: 'BE 15-Min Capacity Peak',
    label: 'BE 15-Min Quarter-Hourly Capacity Peak',
    country: 'BE',
    defaultCapTariff: '4.2',
  },
  {
    id: 'se_bess_intraday_arbitrage',
    shortLabel: 'SE3 MARI/PICASSO Arbitrage',
    label: 'SE3 15-Min MARI/PICASSO BESS Arbitrage',
    country: 'SE',
    defaultCapTariff: '3.1',
  },
]

const MITIGATION_LABELS: Record<string, { title: string; detail: string }> = {
  REQUIRE_DMD_SUBMETER: {
    title: 'Require Dedicated Measurement Device (DMD) sub-metering',
    detail:
      'SDA-claimed curtailment diverges significantly from true DMD delivery; mandate sub-meter settlement under EU NC DR.',
  },
  SWITCH_TO_WEATHER_REGRESSION_CBL: {
    title: 'Switch CBL to Weather Regression (HDH/CDH OLS)',
    detail:
      'Unexplained pre-event load shift distorts ratio-adjusted CBLs; regression against degree-hours isolates weather from gaming.',
  },
  CAP_SDA_SYMMETRIC: {
    title: 'Enforce strict symmetric Same-Day Adjustment cap',
    detail:
      'Pre-event inflation z-score exceeds threshold; tighten symmetric SDA cap or disable upward-only adjustment.',
  },
  MONITOR_POST_EVENT_REBOUND: {
    title: 'Monitor post-event snapback / rebound erosion',
    detail:
      'Post-event catch-up demand exceeds 30% of claimed curtailment; evaluate net system benefit across recovery hours.',
  },
}

function formatNumber(value: number, digits = 1): string {
  if (!Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatSigned(value: number, digits = 2, suffix = ''): string {
  if (!Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${formatNumber(value, digits)}${suffix}`
}

function formatEur(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  const abs = formatNumber(Math.abs(value), digits)
  return value < 0 ? `-€${abs}` : `€${abs}`
}

function formatSignedEur(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return '—'
  const abs = formatNumber(Math.abs(value), digits)
  if (value > 0) return `+€${abs}`
  if (value < 0) return `-€${abs}`
  return `€${abs}`
}

function riskBadgeVariant(tier: GamingRiskTier): 'success' | 'warning' | 'danger' {
  if (tier === 'high') return 'danger'
  if (tier === 'moderate') return 'warning'
  return 'success'
}

function riskProgressVariant(tier: GamingRiskTier): 'success' | 'warning' | 'danger' {
  if (tier === 'high') return 'danger'
  if (tier === 'moderate') return 'warning'
  return 'success'
}

function methodShortName(methodId: CblMethodId): string {
  switch (methodId) {
    case 'ten_of_ten':
      return '10-of-10 (Baseline)'
    case 'high_4_of_5':
      return 'High 4-of-5'
    case 'middle_4_of_6':
      return 'Middle 4-of-6'
    case 'same_day_adjusted':
      return 'Same-Day Adjusted'
    case 'weather_regression':
      return 'Weather Regression'
  }
}

function parseOptionalFinite(raw: string): number | undefined {
  const trimmed = raw.trim()
  if (!trimmed) return undefined
  const parsed = Number(trimmed)
  return Number.isFinite(parsed) ? parsed : undefined
}

function buildStepLabels(nSteps: number, dtHours: number): string[] {
  return Array.from({ length: nSteps }, (_, idx) => {
    const totalMinutes = Math.round(idx * dtHours * 60)
    const hours = Math.floor(totalMinutes / 60)
    const minutes = totalMinutes % 60
    return `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}`
  })
}

export function MarketComplianceWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<'nc-dr' | 'mtu-15min'>('nc-dr')

  // DB environments for optional hydration
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')

  // Tab 1: NC DR CBL Benchmark & Gaming Risk Audit state
  const [drPreset, setDrPreset] = useState<NcDrPresetId>('clean_weather_shift_nl')
  const [drPriceInput, setDrPriceInput] = useState<string>('')
  const [sdaCapPctInput, setSdaCapPctInput] = useState<string>('20')
  const [drResult, setDrResult] = useState<NcDrAuditResponse | null>(null)
  const [drLoading, setDrLoading] = useState<boolean>(false)
  const [drError, setDrError] = useState<string | null>(null)

  // Tab 2: 15-Min MTU Settlement Alignment state
  const [mtuPreset, setMtuPreset] = useState<MtuPresetId>('nl_solar_ramp_negative_prices')
  const [capacityTariffInput, setCapacityTariffInput] = useState<string>('')
  const [mtuResult, setMtuResult] = useState<Mtu15MinImpactResponse | null>(null)
  const [mtuLoading, setMtuLoading] = useState<boolean>(false)
  const [mtuError, setMtuError] = useState<string | null>(null)

  const parsedEnvId = selectedEnvId === 'none' ? undefined : Number(selectedEnvId)

  // Load owned DB environments (StrictMode-safe with cancelled guard)
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        // Non-blocking: workbench remains usable with labelled sample presets
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const executeNcDrAudit = useCallback(
    async (
      presetOverride?: NcDrPresetId,
      envOverride?: number | undefined,
      signal?: AbortSignal,
    ) => {
      if (!token) return
      const targetPreset = presetOverride ?? drPreset
      const targetEnv = envOverride !== undefined ? envOverride : parsedEnvId
      const drPrice = parseOptionalFinite(drPriceInput)
      const sdaPct = parseOptionalFinite(sdaCapPctInput)
      const sdaFraction =
        sdaPct !== undefined ? Math.min(1, Math.max(0, sdaPct / 100)) : undefined

      setDrLoading(true)
      setDrError(null)
      try {
        const res = await runNcDrAudit(
          token,
          {
            preset: targetPreset,
            environment_id: targetEnv,
            ...(drPrice !== undefined && drPrice >= 0
              ? { dr_activation_price_eur_per_mwh: drPrice }
              : {}),
            ...(sdaFraction !== undefined ? { sda_cap_fraction: sdaFraction } : {}),
          },
          signal,
        )
        if (!signal?.aborted) {
          setDrResult(res)
        }
      } catch (err) {
        if (signal?.aborted) return
        setDrError(
          err instanceof Error ? err.message : 'Failed to run EU NC DR baseline audit.',
        )
      } finally {
        if (!signal?.aborted) {
          setDrLoading(false)
        }
      }
    },
    [token, drPreset, parsedEnvId, drPriceInput, sdaCapPctInput],
  )

  const executeMtuAudit = useCallback(
    async (
      presetOverride?: MtuPresetId,
      envOverride?: number | undefined,
      signal?: AbortSignal,
    ) => {
      if (!token) return
      const targetPreset = presetOverride ?? mtuPreset
      const targetEnv = envOverride !== undefined ? envOverride : parsedEnvId
      const capTariff = parseOptionalFinite(capacityTariffInput)

      setMtuLoading(true)
      setMtuError(null)
      try {
        const res = await runMtu15MinImpact(
          token,
          {
            preset: targetPreset,
            environment_id: targetEnv,
            ...(capTariff !== undefined && capTariff >= 0
              ? { capacity_tariff_eur_per_kw: capTariff }
              : {}),
          },
          signal,
        )
        if (!signal?.aborted) {
          setMtuResult(res)
        }
      } catch (err) {
        if (signal?.aborted) return
        setMtuError(
          err instanceof Error
            ? err.message
            : 'Failed to evaluate 15-min MTU settlement alignment.',
        )
      } finally {
        if (!signal?.aborted) {
          setMtuLoading(false)
        }
      }
    },
    [token, mtuPreset, parsedEnvId, capacityTariffInput],
  )

  // StrictMode-safe initial auto-load for NC DR tab (guarded on committed state, no ref lock)
  useEffect(() => {
    if (!token || drResult !== null || drError !== null) return
    let cancelled = false
    const controller = new AbortController()
    runNcDrAudit(token, { preset: 'clean_weather_shift_nl' }, controller.signal)
      .then((res) => {
        if (!cancelled) {
          setDrResult(res)
        }
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted) return
        setDrError(
          err instanceof Error ? err.message : 'Failed to load initial NC DR audit.',
        )
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [token, drResult, drError])

  // StrictMode-safe initial auto-load for 15-min MTU tab when visited (guarded on committed state)
  useEffect(() => {
    if (!token || activeTab !== 'mtu-15min' || mtuResult !== null || mtuError !== null) {
      return
    }
    let cancelled = false
    const controller = new AbortController()
    runMtu15MinImpact(
      token,
      { preset: 'nl_solar_ramp_negative_prices' },
      controller.signal,
    )
      .then((res) => {
        if (!cancelled) {
          setMtuResult(res)
        }
      })
      .catch((err) => {
        if (cancelled || controller.signal.aborted) return
        setMtuError(
          err instanceof Error ? err.message : 'Failed to load initial 15-min MTU audit.',
        )
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [token, activeTab, mtuResult, mtuError])

  const isDrBusy = drLoading || (Boolean(token) && drResult === null && drError === null)
  const isMtuBusy =
    mtuLoading ||
    (Boolean(token) && activeTab === 'mtu-15min' && mtuResult === null && mtuError === null)

  const handleSelectDrPreset = (nextPreset: NcDrPresetId) => {
    setDrPreset(nextPreset)
    void executeNcDrAudit(nextPreset)
  }

  const handleSelectMtuPreset = (nextPreset: MtuPresetId) => {
    setMtuPreset(nextPreset)
    void executeMtuAudit(nextPreset)
  }

  const handleEnvChange = (nextEnv: string) => {
    setSelectedEnvId(nextEnv)
    const nextEnvId = nextEnv === 'none' ? undefined : Number(nextEnv)
    if (activeTab === 'nc-dr') {
      void executeNcDrAudit(drPreset, nextEnvId)
    } else {
      void executeMtuAudit(mtuPreset, nextEnvId)
    }
  }

  // ── Chart 1: 5-CBL Curve Overlay vs DMD Counterfactual & Metered Load ──────
  const cblChartOption = useMemo<EChartsOption>(() => {
    if (!drResult) return {}
    const { benchmark, event_day_metered_kw, counterfactual_true_load_kw } = drResult
    const labels = buildStepLabels(benchmark.n_steps, benchmark.dt_hours)
    const byId = Object.fromEntries(
      benchmark.methods.map((m) => [m.method_id, m]),
    ) as Record<CblMethodId, NcDrAuditResponse['benchmark']['methods'][number]>

    const preStart = benchmark.pre_event_window_indices[0]
    const preEnd =
      benchmark.pre_event_window_indices[benchmark.pre_event_window_indices.length - 1]
    const evtStart = benchmark.event_window_indices[0]
    const evtEnd =
      benchmark.event_window_indices[benchmark.event_window_indices.length - 1]

    return {
      tooltip: {
        trigger: 'axis',
        valueFormatter: (val) =>
          typeof val === 'number' ? `${formatNumber(val, 1)} kW` : String(val ?? ''),
      },
      legend: {
        bottom: 0,
        type: 'scroll',
      },
      grid: { left: 56, right: 24, top: 28, bottom: 52 },
      xAxis: {
        type: 'category',
        data: labels,
        name: 'Hour',
        nameGap: 24,
      },
      yAxis: {
        type: 'value',
        name: 'Power (kW)',
      },
      series: [
        {
          id: 'dmd-counterfactual',
          name: 'DMD Counterfactual (True)',
          type: 'line',
          data: counterfactual_true_load_kw,
          smooth: false,
          symbol: 'none',
          lineStyle: { width: 2.5, color: chartTheme.textColor },
          itemStyle: { color: chartTheme.textColor },
          markArea: {
            silent: true,
            data: [
              [
                {
                  name: 'Pre-Event SDA',
                  xAxis: labels[preStart],
                  itemStyle: { color: chartTheme.warning, opacity: 0.1 },
                },
                { xAxis: labels[preEnd] },
              ],
              [
                {
                  name: 'DR Event Window',
                  xAxis: labels[evtStart],
                  itemStyle: { color: chartTheme.info, opacity: 0.14 },
                },
                { xAxis: labels[evtEnd] },
              ],
            ],
          },
        },
        {
          id: 'event-metered',
          name: 'Event-Day Metered',
          type: 'line',
          data: event_day_metered_kw,
          smooth: false,
          symbol: 'circle',
          symbolSize: 4,
          lineStyle: { width: 2.5, color: chartTheme.danger },
          itemStyle: { color: chartTheme.danger },
        },
        {
          id: 'cbl-ten-of-ten',
          name: '10-of-10 (Baseline)',
          type: 'line',
          data: byId.ten_of_ten?.cbl_kw ?? [],
          symbol: 'none',
          lineStyle: { width: 1.75, type: 'dashed', color: chartTheme.status.gray },
          itemStyle: { color: chartTheme.status.gray },
        },
        {
          id: 'cbl-high-4-of-5',
          name: 'High 4-of-5',
          type: 'line',
          data: byId.high_4_of_5?.cbl_kw ?? [],
          symbol: 'none',
          lineStyle: { width: 1.5, type: 'dotted', color: chartTheme.status.indigo },
          itemStyle: { color: chartTheme.status.indigo },
        },
        {
          id: 'cbl-middle-4-of-6',
          name: 'Middle 4-of-6',
          type: 'line',
          data: byId.middle_4_of_6?.cbl_kw ?? [],
          symbol: 'none',
          lineStyle: { width: 1.5, type: 'dotted', color: chartTheme.status.cyan },
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          id: 'cbl-sda',
          name: 'Same-Day Adjusted (SDA)',
          type: 'line',
          data: byId.same_day_adjusted?.cbl_kw ?? [],
          symbol: 'none',
          lineStyle: { width: 2.2, color: chartTheme.warning },
          itemStyle: { color: chartTheme.warning },
        },
        {
          id: 'cbl-weather-ols',
          name: 'Weather Regression (OLS)',
          type: 'line',
          data: byId.weather_regression?.cbl_kw ?? [],
          symbol: 'none',
          lineStyle: { width: 2.2, color: chartTheme.success },
          itemStyle: { color: chartTheme.success },
        },
      ],
    }
  }, [drResult, chartTheme])

  // ── Chart 2: 60-Min Flat Baseline vs 15-Min MTU Power & Spot Price Overlay ─
  const mtuChartOption = useMemo<EChartsOption>(() => {
    if (!mtuResult) return {}
    const labels = buildStepLabels(mtuResult.n_quarters, 0.25)
    return {
      tooltip: {
        trigger: 'axis',
      },
      legend: {
        bottom: 0,
        type: 'scroll',
      },
      grid: { left: 56, right: 56, top: 28, bottom: 52 },
      xAxis: {
        type: 'category',
        data: labels,
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (kW)',
        },
        {
          type: 'value',
          name: 'Price (€/MWh)',
          splitLine: { show: false },
        },
      ],
      series: [
        {
          id: 'mtu-net-15',
          name: 'Net Grid 15-Min (kW)',
          type: 'line',
          yAxisIndex: 0,
          data: mtuResult.series.net_15min_kw,
          symbol: 'none',
          lineStyle: { width: 2.2, color: chartTheme.status.blue },
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          id: 'mtu-net-60',
          name: '60-Min Flat Baseline (kW)',
          type: 'line',
          step: 'end',
          yAxisIndex: 0,
          data: mtuResult.series.net_60min_expanded_kw,
          symbol: 'none',
          lineStyle: { width: 2, type: 'dashed', color: chartTheme.status.gray },
          itemStyle: { color: chartTheme.status.gray },
        },
        {
          id: 'mtu-bess-15',
          name: 'BESS 15-Min Dispatch (kW)',
          type: 'bar',
          yAxisIndex: 0,
          data: mtuResult.series.bess_dispatch_15min_kw,
          barMaxWidth: 8,
          itemStyle: { color: chartTheme.status.emerald, opacity: 0.45 },
        },
        {
          id: 'mtu-price-15',
          name: '15-Min Spot Price (€/MWh)',
          type: 'line',
          yAxisIndex: 1,
          data: mtuResult.series.price_15min_eur_per_mwh,
          symbol: 'none',
          lineStyle: { width: 2, color: chartTheme.status.violet },
          itemStyle: { color: chartTheme.status.violet },
        },
        {
          id: 'mtu-price-60',
          name: '60-Min Spot Avg (€/MWh)',
          type: 'line',
          step: 'end',
          yAxisIndex: 1,
          data: mtuResult.series.price_60min_expanded_eur_per_mwh,
          symbol: 'none',
          lineStyle: { width: 1.5, type: 'dotted', color: chartTheme.warning },
          itemStyle: { color: chartTheme.warning },
        },
      ],
    }
  }, [mtuResult, chartTheme])

  const activeEnvContext =
    activeTab === 'nc-dr'
      ? drResult?.environment_context ?? null
      : mtuResult?.environment_context ?? null

  return (
    <DashboardPageShell
      header={
        <PageHeader
          eyebrow="EU WP3 T3.4 · Market Compliance"
          title="NC DR Baseline-Gaming Auditor & 15-Min MTU Workbench"
          description="Benchmark five EU Network Code on Demand Response (NC DR) CBL methodologies against Dedicated Measurement Device (DMD) truth, audit pre-event sandbagging risk, and quantify 60-min vs 15-min MTU SDAC/MARI/PICASSO settlement deltas."
          icon={<MonitoringWorkbenchIcon aria-hidden="true" />}
          badge={
            <Badge variant="warning" size="sm">
              Sample scenarios (labelled)
            </Badge>
          }
        >
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="info" size="sm">
              Exact Zero-Sum Settlement Conservation
            </Badge>
            <Badge variant="neutral" size="sm">
              15-Min MTU Energy Conservation (&le; 1e-9 kWh)
            </Badge>
            {activeEnvContext && (
              <Badge variant="brand" size="sm">
                DB Environment: {activeEnvContext.environment_name} ({activeEnvContext.country})
                {activeEnvContext.transformer_capacity_kw !== null
                  ? ` · ${formatNumber(activeEnvContext.transformer_capacity_kw, 0)} kW LEC`
                  : ''}
              </Badge>
            )}
          </div>
        </PageHeader>
      }
    >
      {/* Shared DB Environment Hydration Bar */}
      <Card>
        <CardContent className="flex flex-wrap items-end justify-between gap-4 pt-4">
          <div className="flex flex-wrap items-end gap-4">
            <Field className="min-w-64">
              <FieldLabel htmlFor="compliance-env-select">
                Hydrate from DB Environment (Optional)
              </FieldLabel>
              <Select value={selectedEnvId} onValueChange={handleEnvChange}>
                <SelectTrigger id="compliance-env-select">
                  <SelectValue placeholder="Standalone labelled sample" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Standalone sample scenario (no DB scaling)</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <FieldDescription>
                Hydrates country tariffs, LEC transformer scale, and PV/BESS context from your
                PostgreSQL environment.
              </FieldDescription>
            </Field>
          </div>
          {activeEnvContext && (
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="neutral" size="sm">
                Assets: {activeEnvContext.asset_count}
              </Badge>
              <Badge variant="pv_generation" size="sm">
                PV: {formatNumber(activeEnvContext.pv_capacity_kw, 0)} kW
              </Badge>
              <Badge variant="electric_demand" size="sm">
                BESS: {formatNumber(activeEnvContext.bess_power_kw, 0)} kW /{' '}
                {formatNumber(activeEnvContext.bess_storage_kwh, 0)} kWh
              </Badge>
            </div>
          )}
        </CardContent>
      </Card>

      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as 'nc-dr' | 'mtu-15min')}
        className="flex flex-col gap-5"
      >
        <TabsList>
          <TabsTrigger value="nc-dr">
            <CompareRunsIcon className="size-4" aria-hidden="true" />
            NC DR CBL Benchmark &amp; Gaming Audit
          </TabsTrigger>
          <TabsTrigger value="mtu-15min">
            <BoltWorkbenchIcon className="size-4" aria-hidden="true" />
            15-Min MTU Settlement Alignment (SDAC / MARI / PICASSO)
          </TabsTrigger>
        </TabsList>

        {/* ═══════════════════════════════════════════════════════════════════ */}
        {/* TAB 1: NC DR CBL BENCHMARK & GAMING RISK AUDITOR                    */}
        {/* ═══════════════════════════════════════════════════════════════════ */}
        <TabsContent value="nc-dr" className="flex flex-col gap-5">
          {/* Controls & Quick-Contrast Sample Presets */}
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>EU NC DR Scenario &amp; Parameter Controls</CardTitle>
                  <CardDescription>
                    Compare a clean cold-snap weather shift against synthetic +30% pre-event
                    sandbagging or high-rebound EV depot snapback.
                  </CardDescription>
                </div>
                <Badge variant="warning" size="sm">
                  Sample preset (labelled)
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="flex flex-wrap items-center gap-2">
                {NC_DR_PRESETS.map((preset) => (
                  <Button
                    key={preset.id}
                    type="button"
                    size="sm"
                    variant={drPreset === preset.id ? 'default' : 'outline'}
                    onClick={() => handleSelectDrPreset(preset.id)}
                    disabled={isDrBusy}
                  >
                    {preset.shortLabel} ({preset.country})
                  </Button>
                ))}
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3 lg:grid-cols-4">
                <Field>
                  <FieldLabel htmlFor="dr-price-input">
                    DR Activation Price (€/MWh)
                  </FieldLabel>
                  <Input
                    id="dr-price-input"
                    type="number"
                    min={0}
                    max={10000}
                    step={5}
                    placeholder={
                      drResult
                        ? String(drResult.benchmark.dr_activation_price_eur_per_mwh)
                        : '195'
                    }
                    value={drPriceInput}
                    onChange={(e) => setDrPriceInput(e.target.value)}
                  />
                  <FieldDescription>Leave blank for scenario/country default.</FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor="sda-cap-input">Symmetric SDA Cap (%)</FieldLabel>
                  <Input
                    id="sda-cap-input"
                    type="number"
                    min={0}
                    max={100}
                    step={5}
                    value={sdaCapPctInput}
                    onChange={(e) => setSdaCapPctInput(e.target.value)}
                  />
                  <FieldDescription>NC DR default: ±20% adjustment cap.</FieldDescription>
                </Field>

                <div className="flex items-end sm:col-span-1 lg:col-span-2">
                  <Button
                    type="button"
                    onClick={() => void executeNcDrAudit()}
                    disabled={isDrBusy || !token}
                  >
                    {isDrBusy ? 'Running Audit…' : 'Run NC DR Audit'}
                  </Button>
                </div>
              </div>

              {drResult && (
                <div className="flex flex-wrap items-center gap-2 border-t border-(--border-subtle) pt-3">
                  <Badge variant="neutral" size="sm">
                    {drResult.is_sample_preset ? 'Sample scenario (labelled)' : 'Custom series'}
                  </Badge>
                  <Text as="span" size="xs" tone="soft">
                    {drResult.scenario_description}
                  </Text>
                </div>
              )}
            </CardContent>
          </Card>

          {drError && (
            <Alert variant="danger">
              <AlertTitle>NC DR Audit Failed</AlertTitle>
              <AlertDescription>{drError}</AlertDescription>
            </Alert>
          )}

          {/* KPI Summary Strip */}
          {drResult && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="True DMD Curtailment"
                    value={formatNumber(drResult.benchmark.true_curtailment_kwh, 1)}
                    unit="kWh"
                    sublabel={`Fair DMD value: ${formatEur(drResult.benchmark.fair_dmd_value_eur)}`}
                    tone="brand"
                  />
                </CardContent>
              </Card>

              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="Lowest-Distortion CBL"
                    value={methodShortName(drResult.benchmark.best_method_id)}
                    sublabel={
                      drResult.benchmark.all_settlements_conserved
                        ? 'Settlement conserved (<= 1e-6 €)'
                        : 'Settlement conservation mismatch'
                    }
                    tone={drResult.benchmark.all_settlements_conserved ? 'success' : 'danger'}
                  />
                </CardContent>
              </Card>

              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="Gaming Risk Score"
                    value={formatNumber(drResult.gaming_audit.composite_risk_score, 1)}
                    unit="/ 100"
                    trend={drResult.gaming_audit.risk_tier.toUpperCase()}
                    sublabel={`Pre-event z-score: ${formatSigned(drResult.gaming_audit.pre_event_inflation_zscore, 2)}σ`}
                    tone={riskBadgeVariant(drResult.gaming_audit.risk_tier)}
                  />
                </CardContent>
              </Card>

              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="SDA Unearned Payout"
                    value={formatEur(drResult.gaming_audit.unearned_payout_eur, 2)}
                    sublabel={`DMD divergence: +${formatNumber(drResult.gaming_audit.dmd_divergence_kwh, 1)} kWh`}
                    tone={drResult.gaming_audit.unearned_payout_eur > 5 ? 'danger' : 'success'}
                  />
                </CardContent>
              </Card>
            </div>
          )}

          {/* 5-CBL Overlay Chart */}
          <ChartCard
            title="5-CBL Curve Overlay vs DMD Counterfactual & Metered Load"
            description="Pre-event Same-Day Adjustment (SDA) window and DR event window shaded against true DMD counterfactual ground truth."
            height={360}
            loading={isDrBusy && drResult === null}
            error={drError}
            onRetry={() => void executeNcDrAudit()}
            empty={!isDrBusy && drResult === null}
            actions={
              drResult ? (
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    variant={
                      drResult.benchmark.all_settlements_conserved ? 'success' : 'danger'
                    }
                    size="sm"
                  >
                    <CheckWorkbenchIcon className="size-3.5" aria-hidden="true" />
                    Settlement conserved
                  </Badge>
                  <Badge
                    variant={drResult.benchmark.sda_was_capped ? 'warning' : 'neutral'}
                    size="sm"
                  >
                    SDA ratio: {formatNumber(drResult.benchmark.sda_applied_ratio, 3)}x
                    {drResult.benchmark.sda_was_capped ? ' (capped)' : ''}
                  </Badge>
                </div>
              ) : undefined
            }
          >
            <EChartsBase option={cblChartOption} height={360} />
          </ChartCard>

          {/* 4-Indicator Gaming Risk Audit Card */}
          {drResult && (
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle>4-Indicator Baseline-Gaming Risk Audit</CardTitle>
                    <CardDescription>
                      Weather-shift normalized pre-event inflation, SDA manipulation, post-event
                      rebound, and DMD unearned payout diagnostics.
                    </CardDescription>
                  </div>
                  <Badge
                    variant={riskBadgeVariant(drResult.gaming_audit.risk_tier)}
                    size="md"
                  >
                    {drResult.gaming_audit.risk_tier === 'high' ? (
                      <WarningWorkbenchIcon className="size-3.5" aria-hidden="true" />
                    ) : (
                      <CheckWorkbenchIcon className="size-3.5" aria-hidden="true" />
                    )}
                    Risk Tier: {drResult.gaming_audit.risk_tier.toUpperCase()} (
                    {formatNumber(drResult.gaming_audit.composite_risk_score, 1)} / 100)
                  </Badge>
                </div>
              </CardHeader>
              <CardContent className="flex flex-col gap-5">
                <Progress
                  value={drResult.gaming_audit.composite_risk_score}
                  max={100}
                  label="Composite Gaming Risk Score"
                  variant={riskProgressVariant(drResult.gaming_audit.risk_tier)}
                />

                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-4">
                  <div className="rounded-(--radius-lg) border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                    <Text as="p" size="xs" weight="medium" tone="soft">
                      1. Pre-Event Inflation Z-Score
                    </Text>
                    <Text as="p" size="lg" weight="semibold" className="mt-1 tabular-nums">
                      {formatSigned(drResult.gaming_audit.pre_event_inflation_zscore, 2)}σ
                    </Text>
                    <Text as="p" size="xs" tone="muted" className="mt-1">
                      Unexplained lift:{' '}
                      {formatSigned(drResult.gaming_audit.unexplained_pre_event_shift_kw, 1, ' kW')}{' '}
                      (weather adj: {formatSigned(drResult.gaming_audit.expected_weather_shift_kw, 1, ' kW')})
                    </Text>
                  </div>

                  <div className="rounded-(--radius-lg) border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                    <Text as="p" size="xs" weight="medium" tone="soft">
                      2. SDA Manipulation Index
                    </Text>
                    <Text as="p" size="lg" weight="semibold" className="mt-1 tabular-nums">
                      {formatNumber(drResult.gaming_audit.sda_manipulation_index * 100, 1)}%
                    </Text>
                    <Text as="p" size="xs" tone="muted" className="mt-1">
                      Score contribution:{' '}
                      {formatNumber(
                        drResult.gaming_audit.score_breakdown.sda_manipulation_points,
                        1,
                      )}{' '}
                      / 30 pts
                    </Text>
                  </div>

                  <div className="rounded-(--radius-lg) border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                    <Text as="p" size="xs" weight="medium" tone="soft">
                      3. Post-Event Rebound Ratio
                    </Text>
                    <Text as="p" size="lg" weight="semibold" className="mt-1 tabular-nums">
                      {formatNumber(drResult.gaming_audit.post_event_rebound_ratio * 100, 1)}%
                    </Text>
                    <Text as="p" size="xs" tone="muted" className="mt-1">
                      Recovery excess: {formatNumber(drResult.gaming_audit.post_event_excess_kwh, 1)} kWh
                    </Text>
                  </div>

                  <div className="rounded-(--radius-lg) border border-(--border-subtle) bg-(--surface-subtle) p-3.5">
                    <Text as="p" size="xs" weight="medium" tone="soft">
                      4. DMD Divergence &amp; Unearned Payout
                    </Text>
                    <Text as="p" size="lg" weight="semibold" className="mt-1 tabular-nums">
                      {formatEur(drResult.gaming_audit.unearned_payout_eur, 2)}
                    </Text>
                    <Text as="p" size="xs" tone="muted" className="mt-1">
                      vs 10-of-10 Δ:{' '}
                      {formatSignedEur(
                        drResult.gaming_audit.sda_vs_unadjusted_overpayment_delta_eur,
                        2,
                      )}
                    </Text>
                  </div>
                </div>

                {/* Actionable Mitigation Checklist */}
                <div className="flex flex-col gap-2">
                  <Text as="h3" size="sm" weight="semibold">
                    NC DR Compliance Mitigation Checklist
                  </Text>
                  {drResult.gaming_audit.mitigation_flags.length === 0 ? (
                    <Alert variant="success">
                      <AlertTitle>No gaming anomalies detected</AlertTitle>
                      <AlertDescription>
                        Pre-event load aligns with weather-adjusted history and DMD counterfactual
                        delivery. Standard CBL settlement verification passed.
                      </AlertDescription>
                    </Alert>
                  ) : (
                    <div className="flex flex-col gap-2">
                      {drResult.gaming_audit.mitigation_flags.map((flag) => {
                        const info = MITIGATION_LABELS[flag] ?? {
                          title: flag,
                          detail: 'Review settlement verification rule under EU NC DR.',
                        }
                        return (
                          <div
                            key={flag}
                            className="flex flex-wrap items-start justify-between gap-2 rounded-(--radius-md) border border-(--border-default) bg-(--surface-bg) px-3.5 py-2.5"
                          >
                            <div>
                              <Text as="p" size="sm" weight="medium">
                                {info.title}
                              </Text>
                              <Text as="p" size="xs" tone="soft" className="mt-0.5">
                                {info.detail}
                              </Text>
                            </div>
                            <Badge variant="warning" size="xs">
                              {flag}
                            </Badge>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>
          )}

          {/* 5-CBL Accuracy & Exact Accounting Conservation Table */}
          {drResult && (
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle>CBL Accuracy &amp; Aggregator/BRP Settlement Table</CardTitle>
                    <CardDescription>
                      Exact zero-sum conservation verified across all five methodologies: Aggregator
                      Settlement + BRP Transfer = Fair DMD Value (
                      {formatEur(drResult.benchmark.fair_dmd_value_eur, 2)}).
                    </CardDescription>
                  </div>
                  <Badge variant="success" size="sm">
                    Best: {methodShortName(drResult.benchmark.best_method_id)}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>CBL Method</TableHead>
                      <TableHead className="text-right">Claimed (kWh)</TableHead>
                      <TableHead className="text-right">Rel. Bias (%)</TableHead>
                      <TableHead className="text-right">RRMSE (%)</TableHead>
                      <TableHead className="text-right">RRMSE Δ vs 10-of-10</TableHead>
                      <TableHead className="text-right">Aggregator (€)</TableHead>
                      <TableHead className="text-right">BRP Transfer (€)</TableHead>
                      <TableHead className="text-right">BRP Imbalance Exp. (€)</TableHead>
                      <TableHead className="text-right">Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {drResult.benchmark.methods.map((method) => {
                      const isBest = method.method_id === drResult.benchmark.best_method_id
                      return (
                        <TableRow key={method.method_id}>
                          <TableCell className="font-medium">
                            <div className="flex items-center gap-2">
                              <span>{method.method_label}</span>
                              {isBest && (
                                <Badge variant="brand" size="xs">
                                  Recommended
                                </Badge>
                              )}
                            </div>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(method.claimed_curtailment_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatSigned(method.relative_bias_pct, 2, '%')}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(method.rrmse_pct, 2)}%
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatSigned(
                              method.rrmse_reduction_vs_ten_of_ten_pct,
                              2,
                              ' pp',
                            )}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(method.aggregator_settlement_eur, 2)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatSignedEur(method.brp_transfer_eur, 2)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(method.brp_imbalance_exposure_eur, 2)}
                          </TableCell>
                          <TableCell className="text-right">
                            <Badge
                              variant={method.settlement_conserved ? 'success' : 'danger'}
                              size="xs"
                            >
                              {method.settlement_conserved ? 'Conserved' : 'Drift'}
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

        {/* ═══════════════════════════════════════════════════════════════════ */}
        {/* TAB 2: 15-MINUTE MTU SETTLEMENT ALIGNMENT (SDAC / MARI / PICASSO)   */}
        {/* ═══════════════════════════════════════════════════════════════════ */}
        <TabsContent value="mtu-15min" className="flex flex-col gap-5">
          {/* Controls & NL/BE/SE 15-min Sample Presets */}
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>15-Minute MTU Settlement Scenario Controls</CardTitle>
                  <CardDescription>
                    Evaluate 60-minute hourly flat baseline settlement against 15-minute quarter-hourly
                    SDAC / MARI / PICASSO alignment with exact energy conservation.
                  </CardDescription>
                </div>
                <Badge variant="warning" size="sm">
                  Sample preset (labelled)
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="flex flex-wrap items-center gap-2">
                {MTU_PRESETS.map((preset) => (
                  <Button
                    key={preset.id}
                    type="button"
                    size="sm"
                    variant={mtuPreset === preset.id ? 'default' : 'outline'}
                    onClick={() => handleSelectMtuPreset(preset.id)}
                    disabled={isMtuBusy}
                  >
                    {preset.shortLabel} ({preset.country})
                  </Button>
                ))}
              </div>

              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <Field>
                  <FieldLabel htmlFor="mtu-cap-tariff-input">
                    Capacity Peak Tariff (€/kW)
                  </FieldLabel>
                  <Input
                    id="mtu-cap-tariff-input"
                    type="number"
                    min={0}
                    max={500}
                    step={0.1}
                    placeholder={
                      mtuResult
                        ? String(mtuResult.capacity_tariff_eur_per_kw)
                        : '2.8'
                    }
                    value={capacityTariffInput}
                    onChange={(e) => setCapacityTariffInput(e.target.value)}
                  />
                  <FieldDescription>
                    Overrides quarter-hourly peak demand charge (NL 2.8, SE 3.1, BE 4.2 €/kW).
                  </FieldDescription>
                </Field>

                <div className="flex items-end sm:col-span-2">
                  <Button
                    type="button"
                    onClick={() => void executeMtuAudit()}
                    disabled={isMtuBusy || !token}
                  >
                    {isMtuBusy ? 'Evaluating 15-Min MTU…' : 'Run 15-Min MTU Alignment'}
                  </Button>
                </div>
              </div>

              {mtuResult && (
                <div className="flex flex-wrap items-center gap-2 border-t border-(--border-subtle) pt-3">
                  <Badge variant="neutral" size="sm">
                    {mtuResult.is_sample_preset ? 'Sample scenario (labelled)' : 'Custom series'}
                  </Badge>
                  <Text as="span" size="xs" tone="soft">
                    {mtuResult.scenario_description}
                  </Text>
                </div>
              )}
            </CardContent>
          </Card>

          {mtuError && (
            <Alert variant="danger">
              <AlertTitle>15-Min MTU Evaluation Failed</AlertTitle>
              <AlertDescription>{mtuError}</AlertDescription>
            </Alert>
          )}

          {/* Baseline-Delta KPI Cards */}
          {mtuResult && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="Energy Cost Δ (15m vs 60m)"
                    value={formatSignedEur(mtuResult.energy_cost_delta_eur, 2)}
                    sublabel={`Intra-hour arbitrage gain: ${formatSignedEur(mtuResult.intra_hour_arbitrage_gain_eur, 2)}`}
                    tone={mtuResult.energy_cost_delta_eur <= 0 ? 'success' : 'warning'}
                  />
                </CardContent>
              </Card>

              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="Peak Visibility Δ"
                    value={formatSigned(mtuResult.peak_visibility_delta_kw, 1)}
                    unit="kW"
                    sublabel={`15m ${formatNumber(mtuResult.peak_15min_kw, 1)} vs 60m ${formatNumber(mtuResult.peak_60min_kw, 1)} kW (${formatSignedEur(mtuResult.peak_tariff_delta_eur, 2)})`}
                    tone="warning"
                  />
                </CardContent>
              </Card>

              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="BRP Imbalance Reduction"
                    value={formatNumber(mtuResult.brp_imbalance_reduction_pct, 1)}
                    unit="%"
                    sublabel={`Penalty avoided: ${formatEur(mtuResult.brp_imbalance_reduction_eur, 2)}`}
                    tone="success"
                  />
                </CardContent>
              </Card>

              <Card>
                <CardContent className="pt-4">
                  <CardStat
                    label="Negative-Price Avoidance"
                    value={formatEur(mtuResult.negative_price_exposure_avoided_eur, 2)}
                    sublabel={`Ramp capture: ${formatNumber(mtuResult.intra_hour_ramp_capture_kwh, 1)} kWh`}
                    tone="brand"
                  />
                </CardContent>
              </Card>
            </div>
          )}

          {/* 60-min vs 15-min Overlay Chart */}
          <ChartCard
            title="60-Min Flat Baseline vs 15-Min MTU Net Power & Spot Price Overlay"
            description="Quarter-hourly net grid exchange and BESS ramp dispatch overlaid against 60-minute hourly block averages and spot prices."
            height={380}
            loading={isMtuBusy && mtuResult === null}
            error={mtuError}
            onRetry={() => void executeMtuAudit()}
            empty={!isMtuBusy && mtuResult === null}
            actions={
              mtuResult ? (
                <Badge
                  variant={mtuResult.energy_conserved ? 'success' : 'danger'}
                  size="sm"
                >
                  <CheckWorkbenchIcon className="size-3.5" aria-hidden="true" />
                  Energy conserved (&le; 1e-9 kWh)
                </Badge>
              ) : undefined
            }
          >
            <EChartsBase option={mtuChartOption} height={380} />
          </ChartCard>

          {/* 60-min vs 15-min Settlement Comparison & Conservation Receipt Table */}
          {mtuResult && (
            <Card>
              <CardHeader>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle>60-Min Hourly Baseline vs 15-Min MTU Settlement Ledger</CardTitle>
                    <CardDescription>
                      Energy conservation error:{' '}
                      {mtuResult.energy_conservation_error_kwh.toExponential(2)} kWh across{' '}
                      {mtuResult.n_quarters} quarters ({mtuResult.n_hours} hours).
                    </CardDescription>
                  </div>
                  <Badge
                    variant={mtuResult.energy_conserved ? 'success' : 'danger'}
                    size="sm"
                  >
                    {mtuResult.energy_conserved ? 'Exact Conservation Verified' : 'Check Error'}
                  </Badge>
                </div>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Settlement Metric</TableHead>
                      <TableHead className="text-right">60-Min Baseline</TableHead>
                      <TableHead className="text-right">15-Min MTU</TableHead>
                      <TableHead className="text-right">Delta (15m − 60m)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    <TableRow>
                      <TableCell className="font-medium">Total Net Grid Energy (kWh)</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.total_net_energy_60min_kwh, 3)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.total_net_energy_15min_kwh, 3)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {mtuResult.energy_conservation_error_kwh.toExponential(2)} kWh
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="font-medium">Energy Settlement Cost (€)</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatEur(mtuResult.energy_cost_60min_eur, 2)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatEur(mtuResult.energy_cost_15min_eur, 2)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatSignedEur(mtuResult.energy_cost_delta_eur, 2)}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="font-medium">Peak Import Demand (kW)</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.peak_60min_kw, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.peak_15min_kw, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatSigned(mtuResult.peak_visibility_delta_kw, 1, ' kW')}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="font-medium">Capacity Peak Tariff (€)</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatEur(mtuResult.peak_tariff_60min_eur, 2)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatEur(mtuResult.peak_tariff_15min_eur, 2)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatSignedEur(mtuResult.peak_tariff_delta_eur, 2)}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="font-medium">Negative-Price Export Volume (kWh)</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.negative_price_export_kwh_60min, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.negative_price_export_kwh_15min, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatSigned(
                          mtuResult.negative_price_export_kwh_15min -
                            mtuResult.negative_price_export_kwh_60min,
                          1,
                          ' kWh',
                        )}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="font-medium">BRP Imbalance Volume (kWh)</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.brp_imbalance_kwh_60min, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatNumber(mtuResult.brp_imbalance_kwh_15min, 1)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        -{formatNumber(mtuResult.brp_imbalance_reduction_pct, 1)}%
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="font-medium">BRP Imbalance Penalty (€)</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatEur(mtuResult.brp_imbalance_penalty_60min_eur, 2)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatEur(mtuResult.brp_imbalance_penalty_15min_eur, 2)}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">
                        {formatSignedEur(-mtuResult.brp_imbalance_reduction_eur, 2)}
                      </TableCell>
                    </TableRow>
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
