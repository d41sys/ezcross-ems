'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import { DashboardPageShell } from '@/components/layout'
import type { EChartsOption } from 'echarts'
import {
  Activity,
  Layers,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
  Zap,
} from 'lucide-react'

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
  CardStat,
  CardTitle,
  ChartCard,
  Input,
  PageHeader,
  PlusWorkbenchIcon,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Separator,
  Slider,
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
  TrashWorkbenchIcon,
} from '@/components/ui'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import {
  getEnvironments,
  runAncillaryRevenueStack,
  runPortfolioPrequalification,
  type Environment,
  type PortfolioPrequalificationResponse,
  type PortfolioPresetId,
  type RevenueStackPresetId,
  type RevenueStackResponse,
  type VppAssetInput,
  type VppAssetType,
} from '@/lib/api'

const REVENUE_PRESETS: ReadonlyArray<{
  id: RevenueStackPresetId
  label: string
  country: string
  summary: string
}> = [
  {
    id: 'se_bengtsfors_3500kwh_fcr_afrr',
    label: 'SE3 Bengtsfors 3.5 MWh BESS (FCR + aFRR + DA)',
    country: 'SE',
    summary: '3,500 kWh / 1,500 kW BESS stacking FCR 4h blocks, PICASSO aFRR & DA',
  },
  {
    id: 'nl_commercial_bess_fcr_peak',
    label: 'NL Commercial Park 1.0 MWh BESS (FCR + Peak Shaving)',
    country: 'NL',
    summary: '1,000 kWh / 500 kW BESS combining BTM peak shaving & FCR/aFRR',
  },
  {
    id: 'be_lec_bess_afrr_mfrr',
    label: 'BE Local Energy Community 2.0 MWh BESS (aFRR + mFRR)',
    country: 'BE',
    summary: '2,000 kWh / 800 kW BESS targeting PICASSO aFRR & MARI mFRR',
  },
]

const PORTFOLIO_PRESETS: ReadonlyArray<{
  id: PortfolioPresetId
  label: string
  country: string
  summary: string
}> = [
  {
    id: 'se_bengtsfors_mixed_vpp',
    label: 'SE3 Bengtsfors Mixed DER Pool (3.5 MW / 5 types)',
    country: 'SE',
    summary: 'BESS + Heat Pump + Biomass CHP + EV Fleet + Curtailable PV',
  },
  {
    id: 'nl_commercial_flex_pool',
    label: 'NL Commercial Flexibility Pool (2.4 MW / 6 types)',
    country: 'NL',
    summary: 'BESS + EV Hub + Cold-Store Load + Heat Pump + PV + CHP',
  },
  {
    id: 'be_lec_aggregated_ders',
    label: 'BE LEC Aggregated DER Pool (1.35 MW / 5 types)',
    country: 'BE',
    summary: 'Community BESS + Shared EV + HVAC Load + HP + Rooftop PV',
  },
]

const VPP_ASSET_TYPE_OPTIONS: ReadonlyArray<{ value: VppAssetType; label: string }> = [
  { value: 'bess', label: 'BESS' },
  { value: 'ev_fleet', label: 'EV Fleet' },
  { value: 'flexible_load', label: 'Flexible Load' },
  { value: 'heat_pump', label: 'Heat Pump' },
  { value: 'chp', label: 'CHP' },
  { value: 'pv_curtailable', label: 'Curtailable PV' },
  { value: 'wind_curtailable', label: 'Curtailable Wind' },
  { value: 'genset', label: 'Backup Genset' },
]

function formatEur(value: number): string {
  const sign = value < 0 ? '-' : ''
  return `${sign}€${Math.abs(value).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`
}

function formatKw(value: number): string {
  return `${value.toLocaleString('en-US', {
    minimumFractionDigits: 0,
    maximumFractionDigits: 1,
  })} kW`
}

function formatPct(value: number): string {
  return `${value.toLocaleString('en-US', {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  })}%`
}

function dataSourceBadgeProps(source: string): {
  label: string
  variant: 'success' | 'warning' | 'info'
} {
  if (source.startsWith('database')) {
    return { label: 'Database', variant: 'success' }
  }
  if (source === 'user_supplied') {
    return { label: 'Custom input', variant: 'info' }
  }
  return { label: 'Sample scenario (labelled)', variant: 'warning' }
}

export function AncillaryMarketsWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<'stack' | 'portfolio'>('stack')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [envLoadError, setEnvLoadError] = useState<string | null>(null)

  // ── Tab 1: Multi-Market Revenue Stack state ────────────────────────────────
  const [stackSource, setStackSource] = useState<string>(
    'preset:se_bengtsfors_3500kwh_fcr_afrr',
  )
  const [enableFcr, setEnableFcr] = useState(true)
  const [enableAfrr, setEnableAfrr] = useState(true)
  const [enableMfrr, setEnableMfrr] = useState(true)
  const [enableDa, setEnableDa] = useState(true)
  const [enablePeakShaving, setEnablePeakShaving] = useState(false)
  const [enableLerRecovery, setEnableLerRecovery] = useState(true)
  const [fcrLerDuration, setFcrLerDuration] = useState<'0.25' | '0.5'>('0.5')
  const [horizonSteps, setHorizonSteps] = useState<'24' | '48' | '72'>('24')

  const [stackResult, setStackResult] = useState<RevenueStackResponse | null>(null)
  const [stackLoading, setStackLoading] = useState(false)
  const [stackError, setStackError] = useState<string | null>(null)

  // ── Tab 2: Portfolio Firm Capacity & Prequalification state ────────────────
  const [portfolioSource, setPortfolioSource] = useState<string>(
    'preset:se_bengtsfors_mixed_vpp',
  )
  const [confidenceLevel, setConfidenceLevel] = useState<number>(0.95)
  const [editableAssets, setEditableAssets] = useState<VppAssetInput[]>([])
  const [assetsCustomized, setAssetsCustomized] = useState(false)

  const [portfolioResult, setPortfolioResult] =
    useState<PortfolioPrequalificationResponse | null>(null)
  const [portfolioLoading, setPortfolioLoading] = useState(false)
  const [portfolioError, setPortfolioError] = useState<string | null>(null)

  // ── Load persisted DB Environments (StrictMode-safe) ──────────────────────
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) {
          setEnvironments(list)
          setEnvLoadError(null)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setEnvLoadError(
            err instanceof Error ? err.message : 'Unable to load environments',
          )
        }
      })
    return () => {
      cancelled = true
    }
  }, [token])

  // ── Execute Tab 1: Revenue Stack ──────────────────────────────────────────
  const executeRevenueStack = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setStackLoading(true)
      setStackError(null)
      try {
        const isEnv = stackSource.startsWith('env:')
        const payload = {
          environment_id: isEnv ? Number(stackSource.slice(4)) : null,
          sample_preset: !isEnv
            ? (stackSource.slice(7) as RevenueStackPresetId)
            : null,
          horizon_steps: Number(horizonSteps),
          dt_hours: 1.0,
          enable_fcr: enableFcr,
          enable_afrr: enableAfrr,
          enable_mfrr: enableMfrr,
          enable_da: enableDa,
          enable_peak_shaving: enablePeakShaving,
          enable_ler_recovery: enableLerRecovery,
          fcr_ler_duration_h: Number(fcrLerDuration),
          fcr_block_hours: 4.0,
          enforce_fcr_blocks: true,
        }
        const res = await runAncillaryRevenueStack(token, payload, signal)
        if (!signal?.aborted) {
          setStackResult(res)
        }
      } catch (err: unknown) {
        if (signal?.aborted) return
        setStackError(
          err instanceof Error ? err.message : 'Revenue stack calculation failed',
        )
      } finally {
        if (!signal?.aborted) {
          setStackLoading(false)
        }
      }
    },
    [
      token,
      stackSource,
      horizonSteps,
      enableFcr,
      enableAfrr,
      enableMfrr,
      enableDa,
      enablePeakShaving,
      enableLerRecovery,
      fcrLerDuration,
    ],
  )

  const effectiveStackLoading =
    stackLoading || (Boolean(token) && stackResult === null && stackError === null)
  const effectivePortfolioLoading =
    portfolioLoading ||
    (Boolean(token) && portfolioResult === null && portfolioError === null)

  // Initial auto-load for Tab 1 (guarded on committed state, StrictMode-safe)
  useEffect(() => {
    if (!token || stackResult !== null || stackError !== null) return
    const controller = new AbortController()
    let cancelled = false
    runAncillaryRevenueStack(
      token,
      {
        sample_preset: 'se_bengtsfors_3500kwh_fcr_afrr',
        horizon_steps: 24,
        dt_hours: 1.0,
        enable_fcr: true,
        enable_afrr: true,
        enable_mfrr: true,
        enable_da: true,
        enable_peak_shaving: false,
        enable_ler_recovery: true,
        fcr_ler_duration_h: 0.5,
        fcr_block_hours: 4.0,
        enforce_fcr_blocks: true,
      },
      controller.signal,
    )
      .then((res) => {
        if (!cancelled) {
          setStackResult(res)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled && !controller.signal.aborted) {
          setStackError(
            err instanceof Error ? err.message : 'Revenue stack calculation failed',
          )
        }
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [token, stackResult, stackError])

  // ── Execute Tab 2: Portfolio Prequalification ─────────────────────────────
  const executePortfolio = useCallback(
    async (useCustomAssets: boolean, signal?: AbortSignal) => {
      if (!token) return
      setPortfolioLoading(true)
      setPortfolioError(null)
      try {
        const isEnv = portfolioSource.startsWith('env:')
        const payload = {
          environment_id:
            !useCustomAssets && isEnv ? Number(portfolioSource.slice(4)) : null,
          sample_preset:
            !useCustomAssets && !isEnv
              ? (portfolioSource.slice(7) as PortfolioPresetId)
              : null,
          assets: useCustomAssets && editableAssets.length > 0 ? editableAssets : null,
          confidence_level: confidenceLevel,
          run_sample_activation: true,
          step_hours: 1.0,
          activation_price_eur_per_kwh: 0.18,
          capacity_price_eur_per_kw_h: 0.015,
          penalty_eur_per_kwh: 0.5,
        }
        const res = await runPortfolioPrequalification(token, payload, signal)
        if (!signal?.aborted) {
          setPortfolioResult(res)
          if (!useCustomAssets) {
            setEditableAssets(res.included_assets)
            setAssetsCustomized(false)
          }
        }
      } catch (err: unknown) {
        if (signal?.aborted) return
        setPortfolioError(
          err instanceof Error
            ? err.message
            : 'Portfolio prequalification calculation failed',
        )
      } finally {
        if (!signal?.aborted) {
          setPortfolioLoading(false)
        }
      }
    },
    [token, portfolioSource, editableAssets, confidenceLevel],
  )

  // Initial auto-load for Tab 2 (guarded on committed state, StrictMode-safe)
  useEffect(() => {
    if (!token || portfolioResult !== null || portfolioError !== null) return
    const controller = new AbortController()
    let cancelled = false
    runPortfolioPrequalification(
      token,
      {
        sample_preset: 'se_bengtsfors_mixed_vpp',
        confidence_level: 0.95,
        run_sample_activation: true,
        step_hours: 1.0,
        activation_price_eur_per_kwh: 0.18,
        capacity_price_eur_per_kw_h: 0.015,
        penalty_eur_per_kwh: 0.5,
      },
      controller.signal,
    )
      .then((res) => {
        if (!cancelled) {
          setPortfolioResult(res)
          setEditableAssets(res.included_assets)
          setAssetsCustomized(false)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled && !controller.signal.aborted) {
          setPortfolioError(
            err instanceof Error
              ? err.message
              : 'Portfolio prequalification calculation failed',
          )
        }
      })
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [token, portfolioResult, portfolioError])

  const handleStackSourceChange = (value: string) => {
    setStackSource(value)
    if (value === 'preset:nl_commercial_bess_fcr_peak') {
      setEnablePeakShaving(true)
    } else if (value.startsWith('preset:')) {
      setEnablePeakShaving(false)
    }
  }

  const handleAssetFieldChange = (
    idx: number,
    field: keyof VppAssetInput,
    rawValue: string,
  ) => {
    setAssetsCustomized(true)
    setEditableAssets((prev) =>
      prev.map((item, i) => {
        if (i !== idx) return item
        if (field === 'asset_type') {
          return { ...item, asset_type: rawValue as VppAssetType }
        }
        if (field === 'asset_id' || field === 'label') {
          return { ...item, [field]: rawValue }
        }
        const parsed = Number(rawValue)
        if (!Number.isFinite(parsed)) return item
        return { ...item, [field]: parsed }
      }),
    )
  }

  const handleAddAsset = () => {
    setAssetsCustomized(true)
    setEditableAssets((prev) => [
      ...prev,
      {
        asset_id: `der_custom_${prev.length + 1}`,
        label: `Custom DER #${prev.length + 1}`,
        asset_type: 'bess',
        p_max_kw: 250,
        availability_prob: 0.95,
        ramp_kw_per_min: 1000,
        response_time_s: 2,
        max_duration_hours: 2,
        marginal_activation_cost_eur_per_kwh: 0.07,
        co2_kg_per_kwh: 0.02,
      },
    ])
  }

  const handleRemoveAsset = (idx: number) => {
    if (editableAssets.length <= 1) return
    setAssetsCustomized(true)
    setEditableAssets((prev) => prev.filter((_, i) => i !== idx))
  }

  // ── Chart 1: Stacked Reserve Power & SoC vs LER Headroom ──────────────────
  const dispatchChartOption = useMemo<EChartsOption>(() => {
    if (!stackResult) return {}
    const ts = stackResult.timeseries
    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
      },
      legend: {
        top: 0,
        type: 'scroll',
      },
      grid: {
        left: 56,
        right: 60,
        top: 60,
        bottom: 36,
      },
      xAxis: {
        type: 'category',
        data: ts.step_labels,
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (kW)',
          nameGap: 14,
        },
        {
          type: 'value',
          name: 'SoC (kWh)',
          nameGap: 14,
          min: 0,
          max: Math.ceil(stackResult.bess_summary.energy_capacity_kwh * 1.05),
        },
      ],
      series: [
        {
          name: 'FCR Sym (kW)',
          type: 'bar',
          stack: 'up',
          data: ts.p_fcr_kw,
          itemStyle: { color: chartTheme.accent },
        },
        {
          name: 'aFRR Up (kW)',
          type: 'bar',
          stack: 'up',
          data: ts.p_afrr_up_kw,
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          name: 'mFRR Up (kW)',
          type: 'bar',
          stack: 'up',
          data: ts.p_mfrr_up_kw,
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'Peak Shave (kW)',
          type: 'bar',
          stack: 'up',
          data: ts.p_peak_shave_kw,
          itemStyle: { color: chartTheme.status.orange },
        },
        {
          name: 'DA Net (kW)',
          type: 'line',
          data: ts.p_da_kw,
          lineStyle: { color: chartTheme.status.cyan, width: 2 },
          itemStyle: { color: chartTheme.status.cyan },
          symbol: 'none',
        },
        {
          name: 'SoC (kWh)',
          type: 'line',
          yAxisIndex: 1,
          data: ts.soc_kwh,
          lineStyle: { color: chartTheme.status.yellow, width: 2.5 },
          itemStyle: { color: chartTheme.status.yellow },
          symbol: 'circle',
          symbolSize: 4,
        },
        {
          name: 'LER Upper Bound (kWh)',
          type: 'line',
          yAxisIndex: 1,
          data: ts.ler_soc_upper_kwh,
          lineStyle: {
            color: withAlpha(chartTheme.danger, 0.75),
            width: 1.5,
            type: 'dashed',
          },
          itemStyle: { color: chartTheme.danger },
          symbol: 'none',
        },
        {
          name: 'LER Lower Bound (kWh)',
          type: 'line',
          yAxisIndex: 1,
          data: ts.ler_soc_lower_kwh,
          lineStyle: {
            color: withAlpha(chartTheme.danger, 0.75),
            width: 1.5,
            type: 'dashed',
          },
          itemStyle: { color: chartTheme.danger },
          symbol: 'none',
        },
      ],
    }
  }, [stackResult, chartTheme])

  // ── Chart 2: Itemized Revenue & Cost Breakdown ────────────────────────────
  const revenueWaterfallOption = useMemo<EChartsOption>(() => {
    if (!stackResult) return {}
    const items = [
      { name: 'FCR Cap', value: stackResult.fcr_capacity_eur, color: chartTheme.accent },
      {
        name: 'aFRR Cap',
        value: stackResult.afrr_capacity_eur,
        color: chartTheme.status.indigo,
      },
      {
        name: 'aFRR Energy',
        value: stackResult.afrr_energy_eur,
        color: chartTheme.status.blue,
      },
      {
        name: 'mFRR Cap',
        value: stackResult.mfrr_capacity_eur,
        color: chartTheme.status.violet,
      },
      {
        name: 'mFRR Energy',
        value: stackResult.mfrr_energy_eur,
        color: chartTheme.status.magenta,
      },
      {
        name: 'DA Arbitrage',
        value: stackResult.da_arbitrage_eur,
        color: chartTheme.status.cyan,
      },
      {
        name: 'Peak Shave',
        value: stackResult.peak_shaving_savings_eur,
        color: chartTheme.status.orange,
      },
      {
        name: 'Degradation',
        value: -stackResult.degradation_cost_eur,
        color: chartTheme.danger,
      },
      {
        name: 'Penalties',
        value: -stackResult.non_delivery_penalty_eur,
        color: chartTheme.status.red,
      },
      {
        name: 'Stacked Net',
        value: stackResult.net_value_eur,
        color: chartTheme.success,
      },
      {
        name: 'DA-Only Net',
        value: stackResult.da_only_net_value_eur,
        color: chartTheme.axisColor,
      },
    ]

    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
      },
      grid: {
        left: 60,
        right: 24,
        top: 24,
        bottom: 48,
      },
      xAxis: {
        type: 'category',
        data: items.map((i) => i.name),
        axisLabel: { interval: 0, rotate: 24 },
      },
      yAxis: {
        type: 'value',
        name: 'EUR',
      },
      series: [
        {
          name: 'EUR',
          type: 'bar',
          data: items.map((i) => ({
            value: Number(i.value.toFixed(2)),
            itemStyle: { color: i.color },
          })),
        },
      ],
    }
  }, [stackResult, chartTheme])

  // ── Chart 3: Firm Capacity vs Standalone & N-1 / N-2 Outage ───────────────
  const firmCapacityChartOption = useMemo<EChartsOption>(() => {
    if (!portfolioResult) return {}
    const fc = portfolioResult.firm_capacity
    const rows = [
      { label: 'Total Installed', value: fc.total_installed_kw, color: chartTheme.axisColor },
      { label: 'Expected', value: fc.expected_capacity_kw, color: chartTheme.status.blue },
      {
        label: `Firm (${Math.round(fc.confidence_level * 100)}%)`,
        value: fc.firm_capacity_kw,
        color: chartTheme.accent,
      },
      {
        label: 'Standalone Sum',
        value: fc.standalone_firm_capacity_sum_kw,
        color: chartTheme.status.indigo,
      },
      {
        label: 'Pooling Gain',
        value: fc.pooling_gain_kw,
        color: chartTheme.success,
      },
      { label: 'N-1 Outage', value: fc.n_minus_1_kw, color: chartTheme.warning },
      { label: 'N-2 Outage', value: fc.n_minus_2_kw, color: chartTheme.status.orange },
    ]
    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
      },
      grid: {
        left: 60,
        right: 24,
        top: 24,
        bottom: 44,
      },
      xAxis: {
        type: 'category',
        data: rows.map((r) => r.label),
        axisLabel: { interval: 0, rotate: 18 },
      },
      yAxis: {
        type: 'value',
        name: 'Capacity (kW)',
      },
      series: [
        {
          name: 'Capacity (kW)',
          type: 'bar',
          data: rows.map((r) => ({
            value: Number(r.value.toFixed(1)),
            itemStyle: { color: r.color },
          })),
        },
      ],
    }
  }, [portfolioResult, chartTheme])

  const stackBadge = stackResult
    ? dataSourceBadgeProps(stackResult.data_source)
    : null
  const portfolioBadge = portfolioResult
    ? dataSourceBadgeProps(portfolioResult.data_source)
    : null

  return (
    <DashboardPageShell>
      <Tabs
        value={activeTab}
        onValueChange={(v) => setActiveTab(v as 'stack' | 'portfolio')}
        className="flex flex-col gap-3"
      >
        <section
          data-slot="page-header-card"
          className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none"
        >
          <PageHeader
            size="sm"
            title="Ancillary markets"
            description="Co-stack FCR, aFRR, mFRR, day-ahead arbitrage, and peak shaving against a day-ahead baseline."
            badge={
              activeTab === 'stack' && stackBadge ? (
                <Badge variant={stackBadge.variant} size="sm">
                  {stackBadge.label}
                </Badge>
              ) : activeTab === 'portfolio' && portfolioBadge ? (
                <Badge variant={portfolioBadge.variant} size="sm">
                  {portfolioBadge.label}
                </Badge>
              ) : null
            }
          />
          <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
            <TabsList>
              <TabsTrigger value="stack" className="gap-2">
                <TrendingUp className="size-4" aria-hidden="true" />
                Multi-Market Revenue Stack
              </TabsTrigger>
              <TabsTrigger value="portfolio" className="gap-2">
                <Layers className="size-4" aria-hidden="true" />
                Portfolio Firm Capacity &amp; ENTSO-E Prequalification
              </TabsTrigger>
            </TabsList>
          </div>
        </section>

        {envLoadError && (
          <Alert variant="warning">
            <AlertTitle>Environment list unavailable</AlertTitle>
            <AlertDescription>
              {envLoadError}. You can still evaluate labelled NL/SE/BE sample scenarios or custom parameters.
            </AlertDescription>
          </Alert>
        )}

        {/* ═══════════════════════════════════════════════════════════════════
            TAB 1: MULTI-MARKET REVENUE STACK
           ═══════════════════════════════════════════════════════════════════ */}
        <TabsContent value="stack" className="mt-0 flex flex-col gap-3">
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-12">
            {/* Configuration Sidebar */}
            <Card className="lg:col-span-4">
              <CardHeader>
                <CardTitle>Stack Configuration</CardTitle>
                <CardDescription>
                  Select a database environment BESS or a labelled NL/SE/BE sample scenario.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-5">
                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    BESS &amp; Market Source
                  </Text>
                  <Select value={stackSource} onValueChange={handleStackSourceChange}>
                    <SelectTrigger aria-label="Select BESS and market source">
                      <SelectValue placeholder="Choose source" />
                    </SelectTrigger>
                    <SelectContent>
                      {REVENUE_PRESETS.map((preset) => (
                        <SelectItem key={preset.id} value={`preset:${preset.id}`}>
                          [Sample] {preset.label}
                        </SelectItem>
                      ))}
                      {environments.map((env) => (
                        <SelectItem key={env.id} value={`env:${env.id}`}>
                          [DB] {env.name} ({env.country})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <div className="flex flex-col gap-1.5">
                    <Text as="span" size="xs" weight="medium" tone="soft">
                      FCR LER Duration
                    </Text>
                    <Select
                      value={fcrLerDuration}
                      onValueChange={(v) => setFcrLerDuration(v as '0.25' | '0.5')}
                    >
                      <SelectTrigger aria-label="FCR LER duration">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="0.25">15 min (0.25h)</SelectItem>
                        <SelectItem value="0.5">30 min (0.50h)</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="flex flex-col gap-1.5">
                    <Text as="span" size="xs" weight="medium" tone="soft">
                      Horizon
                    </Text>
                    <Select
                      value={horizonSteps}
                      onValueChange={(v) => setHorizonSteps(v as '24' | '48' | '72')}
                    >
                      <SelectTrigger aria-label="Horizon steps">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="24">24 hours (6 blocks)</SelectItem>
                        <SelectItem value="48">48 hours (12 blocks)</SelectItem>
                        <SelectItem value="72">72 hours (18 blocks)</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <Separator />

                <div className="flex flex-col gap-3">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Active Revenue Streams
                  </Text>
                  <Switch
                    label="FCR Symmetric (4h blocks)"
                    checked={enableFcr}
                    onCheckedChange={setEnableFcr}
                    reverse
                  />
                  <Switch
                    label="aFRR Capacity + Energy (PICASSO)"
                    checked={enableAfrr}
                    onCheckedChange={setEnableAfrr}
                    reverse
                  />
                  <Switch
                    label="mFRR Capacity + Energy (MARI)"
                    checked={enableMfrr}
                    onCheckedChange={setEnableMfrr}
                    reverse
                  />
                  <Switch
                    label="Day-Ahead Spot Arbitrage"
                    checked={enableDa}
                    onCheckedChange={setEnableDa}
                    reverse
                  />
                  <Switch
                    label="Behind-the-Meter Peak Shaving"
                    checked={enablePeakShaving}
                    onCheckedChange={setEnablePeakShaving}
                    reverse
                  />
                  <Switch
                    label="FCR LER Automatic SoC Recovery"
                    checked={enableLerRecovery}
                    onCheckedChange={setEnableLerRecovery}
                    reverse
                  />
                </div>

                <Button
                  type="button"
                  onClick={() => void executeRevenueStack()}
                  disabled={effectiveStackLoading || !token}
                  className="w-full gap-2"
                >
                  {effectiveStackLoading ? (
                    <Spinner className="size-4" />
                  ) : (
                    <RefreshCw className="size-4" aria-hidden="true" />
                  )}
                  Run Multi-Market Stack
                </Button>

                {stackResult && (
                  <div className="flex flex-col gap-2 rounded-lg border border-(--border-subtle) bg-(--surface-subtle) p-3">
                    <Text as="p" size="xs" weight="semibold">
                      Normalized BESS Spec ({stackResult.country})
                    </Text>
                    <div className="grid grid-cols-2 gap-1.5 text-xs text-(--text-soft)">
                      <span>Energy:</span>
                      <span className="text-right font-mono">
                        {stackResult.bess_summary.energy_capacity_kwh.toLocaleString()} kWh
                      </span>
                      <span>Power (Chg/Dis):</span>
                      <span className="text-right font-mono">
                        {stackResult.bess_summary.p_discharge_max_kw.toLocaleString()} kW
                      </span>
                      <span>SoC Band:</span>
                      <span className="text-right font-mono">
                        {stackResult.bess_summary.soc_min_kwh.toFixed(0)}–
                        {stackResult.bess_summary.soc_max_kwh.toFixed(0)} kWh
                      </span>
                      <span>Strategy Mode:</span>
                      <span className="text-right font-mono">
                        {stackResult.bess_summary.strategy_mode}
                      </span>
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>

            {/* Main Results Column */}
            <div className="flex flex-col gap-6 lg:col-span-8">
              {stackError && (
                <Alert variant="danger">
                  <AlertTitle>Revenue stacking failed</AlertTitle>
                  <AlertDescription>{stackError}</AlertDescription>
                </Alert>
              )}

              {stackResult && (
                <>
                  {/* KPI Row */}
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    <Card>
                      <CardContent className="p-4">
                        <CardStat
                          label="Stacked Net Value"
                          value={formatEur(stackResult.net_value_eur)}
                          delta={
                            stackResult.stacking_uplift_pct != null
                              ? Number(stackResult.stacking_uplift_pct.toFixed(1))
                              : undefined
                          }
                          sublabel={`+${formatEur(stackResult.stacking_uplift_eur)} vs DA-only`}
                          tone="success"
                          icon={<TrendingUp />}
                        />
                      </CardContent>
                    </Card>

                    <Card>
                      <CardContent className="p-4">
                        <CardStat
                          label="DA-Only Baseline"
                          value={formatEur(stackResult.da_only_net_value_eur)}
                          sublabel={`Arb ${formatEur(stackResult.da_only_da_arbitrage_eur)}`}
                          tone="blue"
                          icon={<Activity />}
                        />
                      </CardContent>
                    </Card>

                    <Card>
                      <CardContent className="p-4">
                        <CardStat
                          label="Gross Revenue"
                          value={formatEur(stackResult.gross_revenue_eur)}
                          sublabel={`Availability ${formatPct(stackResult.availability_factor * 100)}`}
                          tone="brand"
                          icon={<Zap />}
                        />
                      </CardContent>
                    </Card>

                    <Card>
                      <CardContent className="flex flex-col gap-2 p-4">
                        <Text as="span" size="xs" weight="medium" tone="soft">
                          Physics &amp; Accounting Receipts
                        </Text>
                        <div className="flex flex-wrap gap-1.5">
                          <Badge
                            variant={stackResult.feasible ? 'success' : 'danger'}
                            size="sm"
                          >
                            {stackResult.feasible ? 'Feasible' : 'Infeasible'}
                          </Badge>
                          <Badge
                            variant={stackResult.revenue_reconciled ? 'success' : 'danger'}
                            size="sm"
                          >
                            {stackResult.revenue_reconciled
                              ? 'Revenue reconciled'
                              : 'Revenue drift'}
                          </Badge>
                          <Badge
                            variant={stackResult.energy_reconciled ? 'success' : 'danger'}
                            size="sm"
                          >
                            {stackResult.energy_reconciled
                              ? 'Energy reconciled'
                              : 'Energy drift'}
                          </Badge>
                        </div>
                        <Text as="span" size="xs" tone="muted" mono>
                          Violations: {stackResult.feasibility.total_violations} · Costs:{' '}
                          {formatEur(stackResult.total_costs_eur)}
                        </Text>
                      </CardContent>
                    </Card>
                  </div>

                  {stackResult.notes.length > 0 && (
                    <Alert variant="info">
                      <AlertTitle>Provenance &amp; Scenario Notes</AlertTitle>
                      <AlertDescription>{stackResult.notes.join(' ')}</AlertDescription>
                    </Alert>
                  )}

                  {/* Chart 1: Power Stack + SoC LER Headroom */}
                  <ChartCard
                    title="Co-Stacked Reserve Allocation & LER SoC Envelope"
                    description="Per-step FCR 4h blocks, aFRR/mFRR reserves, peak shaving, DA dispatch, and BESS SoC against FCR Cooperation LER headroom bounds."
                  >
                    <EChartsBase
                      option={dispatchChartOption}
                      height={340}
                      loading={effectiveStackLoading}
                    />
                  </ChartCard>

                  {/* Chart 2: Revenue Waterfall */}
                  <ChartCard
                    title="Itemized Multi-Market Revenue Breakdown vs DA-Only Baseline"
                    description="Capacity payments, activation energy settlements, DA arbitrage, BTM peak-shaving savings, degradation, and penalties."
                  >
                    <EChartsBase
                      option={revenueWaterfallOption}
                      height={300}
                      loading={effectiveStackLoading}
                    />
                  </ChartCard>
                </>
              )}
            </div>
          </div>
        </TabsContent>

        {/* ═══════════════════════════════════════════════════════════════════
            TAB 2: PORTFOLIO FIRM CAPACITY & ENTSO-E PREQUALIFICATION
           ═══════════════════════════════════════════════════════════════════ */}
        <TabsContent value="portfolio" className="mt-6 flex flex-col gap-6">
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            {/* Portfolio Controls */}
            <Card className="lg:col-span-4">
              <CardHeader>
                <CardTitle>Aggregator Pool Settings</CardTitle>
                <CardDescription>
                  Hydrate electrical DER assets from a database environment or evaluate a labelled multi-asset portfolio.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-5">
                <div className="flex flex-col gap-1.5">
                  <Text as="span" size="xs" weight="medium" tone="soft">
                    Portfolio Source
                  </Text>
                  <Select
                    value={portfolioSource}
                    onValueChange={(v) => {
                      setPortfolioSource(v)
                      setAssetsCustomized(false)
                    }}
                  >
                    <SelectTrigger aria-label="Select portfolio source">
                      <SelectValue placeholder="Choose portfolio" />
                    </SelectTrigger>
                    <SelectContent>
                      {PORTFOLIO_PRESETS.map((preset) => (
                        <SelectItem key={preset.id} value={`preset:${preset.id}`}>
                          [Sample] {preset.label}
                        </SelectItem>
                      ))}
                      {environments.map((env) => (
                        <SelectItem key={env.id} value={`env:${env.id}`}>
                          [DB] {env.name} ({env.country})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div className="flex flex-col gap-2">
                  <Slider
                    label="Target Reliability Confidence (α)"
                    value={Math.round(confidenceLevel * 100)}
                    min={85}
                    max={99}
                    step={1}
                    showValue
                    onChange={(pct) => setConfidenceLevel(Number((pct / 100).toFixed(2)))}
                  />
                  <div className="flex gap-2">
                    {[0.9, 0.95, 0.99].map((level) => (
                      <Button
                        key={level}
                        type="button"
                        size="sm"
                        variant={
                          Math.abs(confidenceLevel - level) < 0.005
                            ? 'default'
                            : 'outline'
                        }
                        onClick={() => setConfidenceLevel(level)}
                        className="flex-1"
                      >
                        {Math.round(level * 100)}%
                      </Button>
                    ))}
                  </div>
                </div>

                <div className="flex flex-col gap-2">
                  <Button
                    type="button"
                    onClick={() => void executePortfolio(assetsCustomized)}
                    disabled={effectivePortfolioLoading || !token}
                    className="w-full gap-2"
                  >
                    {effectivePortfolioLoading ? (
                      <Spinner className="size-4" />
                    ) : (
                      <RefreshCw className="size-4" aria-hidden="true" />
                    )}
                    {assetsCustomized
                      ? 'Re-Evaluate Custom DER Pool'
                      : 'Evaluate Portfolio Prequalification'}
                  </Button>
                  {assetsCustomized && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => void executePortfolio(false)}
                      disabled={effectivePortfolioLoading || !token}
                    >
                      Reload Source Assets
                    </Button>
                  )}
                </div>

                {portfolioResult && portfolioResult.excluded_assets.length > 0 && (
                  <Alert variant="warning">
                    <AlertTitle>Excluded Thermal-Only DB Assets</AlertTitle>
                    <AlertDescription>
                      {portfolioResult.excluded_assets
                        .map((a) => `${a.name} (${a.asset_type})`)
                        .join(', ')}{' '}
                      — excluded from electrical balancing pool.
                    </AlertDescription>
                  </Alert>
                )}
              </CardContent>
            </Card>

            {/* Portfolio Results Column */}
            <div className="flex flex-col gap-6 lg:col-span-8">
              {portfolioError && (
                <Alert variant="danger">
                  <AlertTitle>Portfolio evaluation failed</AlertTitle>
                  <AlertDescription>{portfolioError}</AlertDescription>
                </Alert>
              )}

              {portfolioResult && (
                <>
                  {/* KPI Row */}
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    <Card>
                      <CardContent className="p-4">
                        <CardStat
                          label={`Firm Capacity (${Math.round(portfolioResult.firm_capacity.confidence_level * 100)}%)`}
                          value={formatKw(portfolioResult.firm_capacity.firm_capacity_kw)}
                          sublabel={`Achieved ${formatPct(portfolioResult.firm_capacity.achieved_confidence * 100)} (${portfolioResult.firm_capacity.method})`}
                          tone="brand"
                          icon={<ShieldCheck />}
                        />
                      </CardContent>
                    </Card>

                    <Card>
                      <CardContent className="p-4">
                        <CardStat
                          label="Pooling Diversity Gain"
                          value={`+${formatKw(portfolioResult.firm_capacity.pooling_gain_kw)}`}
                          sublabel={`Standalone sum ${formatKw(portfolioResult.firm_capacity.standalone_firm_capacity_sum_kw)}`}
                          tone="success"
                          icon={<Layers />}
                        />
                      </CardContent>
                    </Card>

                    <Card>
                      <CardContent className="p-4">
                        <CardStat
                          label="N-1 / N-2 Outage"
                          value={formatKw(portfolioResult.firm_capacity.n_minus_1_kw)}
                          sublabel={`N-2: ${formatKw(portfolioResult.firm_capacity.n_minus_2_kw)}`}
                          tone="warning"
                          icon={<ShieldAlert />}
                        />
                      </CardContent>
                    </Card>

                    <Card>
                      <CardContent className="flex flex-col gap-2 p-4">
                        <Text as="span" size="xs" weight="medium" tone="soft">
                          Prequalified Markets
                        </Text>
                        <div className="flex flex-wrap gap-1.5">
                          {(['fcr', 'afrr', 'mfrr'] as const).map((prod) => {
                            const item = portfolioResult.prequalification.products[prod]
                            return (
                              <Badge
                                key={prod}
                                variant={item?.prequalified ? 'success' : 'neutral'}
                                size="sm"
                              >
                                {prod.toUpperCase()}:{' '}
                                {item?.prequalified ? 'PASS' : 'FAIL'}
                              </Badge>
                            )
                          })}
                        </div>
                        <Text as="span" size="xs" tone="muted" mono>
                          Max preq:{' '}
                          {formatKw(
                            portfolioResult.prequalification
                              .max_prequalified_capacity_kw,
                          )}
                        </Text>
                      </CardContent>
                    </Card>
                  </div>

                  {/* Chart 3: Firm Capacity vs Standalone & N-1/N-2 */}
                  <ChartCard
                    title="Probabilistic Firm Capacity, Pooling Gain & N-1 / N-2 Adequacy"
                    description="Exact Poisson-Binomial / conservative DP firm capacity compared against standalone asset reliability and largest-unit outages."
                  >
                    <EChartsBase
                      option={firmCapacityChartOption}
                      height={280}
                      loading={effectivePortfolioLoading}
                    />
                  </ChartCard>

                  {/* ENTSO-E Product Prequalification Cards */}
                  <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                    {(['fcr', 'afrr', 'mfrr'] as const).map((prodKey) => {
                      const prod = portfolioResult.prequalification.products[prodKey]
                      if (!prod) return null
                      return (
                        <Card key={prodKey}>
                          <CardHeader
                            action={
                              <Badge
                                variant={prod.prequalified ? 'success' : 'danger'}
                                size="sm"
                              >
                                {prod.prequalified ? 'Prequalified' : 'Not Qualified'}
                              </Badge>
                            }
                          >
                            <CardTitle>{prod.product.toUpperCase()}</CardTitle>
                            <CardDescription>
                              FAT ≤ {prod.spec.full_activation_time_s}s · Min bid{' '}
                              {formatKw(prod.min_bid_kw)}
                            </CardDescription>
                          </CardHeader>
                          <CardContent className="flex flex-col gap-2 text-xs">
                            <div className="flex justify-between">
                              <span className="text-(--text-muted)">Firm Deliverable:</span>
                              <span className="font-mono font-medium">
                                {formatKw(prod.firm_capacity_kw)}
                              </span>
                            </div>
                            <div className="flex justify-between">
                              <span className="text-(--text-muted)">Eligible DERs:</span>
                              <span className="font-mono">
                                {prod.eligible_asset_count} /{' '}
                                {prod.eligible_asset_count + prod.ineligible_asset_count}
                              </span>
                            </div>
                            <div className="flex justify-between">
                              <span className="text-(--text-muted)">N-1 Deliverable:</span>
                              <span className="font-mono">
                                {formatKw(prod.n_minus_1_kw)}
                              </span>
                            </div>
                            {prod.bottlenecks.length > 0 && (
                              <div className="mt-1 flex flex-wrap gap-1">
                                {prod.bottlenecks.map((reason) => (
                                  <Badge key={reason} variant="warning" size="xs">
                                    Bottleneck: {reason}
                                  </Badge>
                                ))}
                              </div>
                            )}
                          </CardContent>
                        </Card>
                      )
                    })}
                  </div>
                </>
              )}
            </div>
          </div>

          {/* Merit-Order vs Pro-Rata Dispatch Comparison Table */}
          {portfolioResult?.dispatch && (
            <Card>
              <CardHeader
                action={
                  <Badge variant="success" size="sm">
                    Activation Cost Savings:{' '}
                    {formatEur(
                      portfolioResult.dispatch.comparison.activation_cost_savings_eur,
                    )}
                  </Badge>
                }
              >
                <CardTitle>Merit-Order vs Equal Pro-Rata Activation Dispatch</CardTitle>
                <CardDescription>
                  Multi-event TSO activation settlement ({portfolioResult.dispatch.event_count}{' '}
                  events, {portfolioResult.dispatch.requested_energy_kwh.toFixed(1)} kWh
                  requested) comparing cost-optimal merit-order dispatch against pro-rata
                  baseline.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Metric</TableHead>
                      <TableHead className="text-right">Pro-Rata Baseline</TableHead>
                      <TableHead className="text-right">Merit-Order Dispatch</TableHead>
                      <TableHead className="text-right">Delta (Merit vs Pro-Rata)</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    <TableRow>
                      <TableCell>Delivered Energy (kWh)</TableCell>
                      <TableCell className="text-right font-mono">
                        {portfolioResult.dispatch.pro_rata.delivered_energy_kwh.toFixed(1)}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {portfolioResult.dispatch.merit_order.delivered_energy_kwh.toFixed(1)}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        +
                        {portfolioResult.dispatch.comparison.shortfall_reduction_kwh.toFixed(
                          1,
                        )}{' '}
                        kWh
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Delivery Rate (%)</TableCell>
                      <TableCell className="text-right font-mono">
                        {formatPct(
                          portfolioResult.dispatch.pro_rata.delivery_rate * 100,
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {formatPct(
                          portfolioResult.dispatch.merit_order.delivery_rate * 100,
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {formatPct(
                          (portfolioResult.dispatch.merit_order.delivery_rate -
                            portfolioResult.dispatch.pro_rata.delivery_rate) *
                            100,
                        )}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Activation Cost (EUR)</TableCell>
                      <TableCell className="text-right font-mono">
                        {formatEur(
                          portfolioResult.dispatch.pro_rata.activation_cost_eur,
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {formatEur(
                          portfolioResult.dispatch.merit_order.activation_cost_eur,
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono text-(--success-foreground)">
                        Saves{' '}
                        {formatEur(
                          portfolioResult.dispatch.comparison.activation_cost_savings_eur,
                        )}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>Non-Delivery Penalty (EUR)</TableCell>
                      <TableCell className="text-right font-mono">
                        {formatEur(
                          portfolioResult.dispatch.pro_rata.non_delivery_penalty_eur,
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {formatEur(
                          portfolioResult.dispatch.merit_order.non_delivery_penalty_eur,
                        )}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {formatEur(
                          portfolioResult.dispatch.merit_order.non_delivery_penalty_eur -
                            portfolioResult.dispatch.pro_rata.non_delivery_penalty_eur,
                        )}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell className="font-medium">Net Profit (EUR)</TableCell>
                      <TableCell className="text-right font-mono">
                        {formatEur(portfolioResult.dispatch.pro_rata.net_profit_eur)}
                      </TableCell>
                      <TableCell className="text-right font-mono font-semibold">
                        {formatEur(portfolioResult.dispatch.merit_order.net_profit_eur)}
                      </TableCell>
                      <TableCell className="text-right font-mono font-semibold text-(--success-foreground)">
                        +
                        {formatEur(
                          portfolioResult.dispatch.comparison.net_profit_gain_eur,
                        )}
                      </TableCell>
                    </TableRow>
                    <TableRow>
                      <TableCell>CO₂ Emissions (kg)</TableCell>
                      <TableCell className="text-right font-mono">
                        {portfolioResult.dispatch.pro_rata.co2_emissions_kg.toFixed(1)}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {portfolioResult.dispatch.merit_order.co2_emissions_kg.toFixed(1)}
                      </TableCell>
                      <TableCell className="text-right font-mono">
                        {portfolioResult.dispatch.comparison.co2_delta_kg >= 0 ? '+' : ''}
                        {portfolioResult.dispatch.comparison.co2_delta_kg.toFixed(1)} kg
                      </TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}

          {/* Interactive DER Portfolio Editor */}
          <Card>
            <CardHeader
              action={
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={handleAddAsset}
                  className="gap-1.5"
                >
                  <PlusWorkbenchIcon className="size-3.5" aria-hidden="true" />
                  Add DER Asset
                </Button>
              }
            >
              <CardTitle>DER Portfolio Composition</CardTitle>
              <CardDescription>
                Inspect or adjust asset capacities, availability probabilities, response latencies, and marginal activation costs, then re-evaluate.
              </CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Asset ID</TableHead>
                    <TableHead>Type</TableHead>
                    <TableHead>P_max (kW)</TableHead>
                    <TableHead>Avail. (0–1)</TableHead>
                    <TableHead>Latency (s)</TableHead>
                    <TableHead>Duration (h)</TableHead>
                    <TableHead>Cost (€/kWh)</TableHead>
                    <TableHead className="w-12" />
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {editableAssets.map((asset, idx) => (
                    <TableRow key={`${asset.asset_id}-${idx}`}>
                      <TableCell className="min-w-[140px]">
                        <Input
                          aria-label={`Asset ID ${idx + 1}`}
                          value={asset.asset_id}
                          onChange={(e) =>
                            handleAssetFieldChange(idx, 'asset_id', e.target.value)
                          }
                        />
                      </TableCell>
                      <TableCell className="min-w-[140px]">
                        <Select
                          value={asset.asset_type}
                          onValueChange={(val) =>
                            handleAssetFieldChange(idx, 'asset_type', val)
                          }
                        >
                          <SelectTrigger aria-label={`Asset type ${idx + 1}`}>
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {VPP_ASSET_TYPE_OPTIONS.map((opt) => (
                              <SelectItem key={opt.value} value={opt.value}>
                                {opt.label}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      </TableCell>
                      <TableCell className="w-28">
                        <Input
                          type="number"
                          min={0}
                          step={10}
                          aria-label={`P_max kW ${idx + 1}`}
                          value={asset.p_max_kw}
                          onChange={(e) =>
                            handleAssetFieldChange(idx, 'p_max_kw', e.target.value)
                          }
                        />
                      </TableCell>
                      <TableCell className="w-24">
                        <Input
                          type="number"
                          min={0.05}
                          max={1}
                          step={0.01}
                          aria-label={`Availability ${idx + 1}`}
                          value={asset.availability_prob}
                          onChange={(e) =>
                            handleAssetFieldChange(
                              idx,
                              'availability_prob',
                              e.target.value,
                            )
                          }
                        />
                      </TableCell>
                      <TableCell className="w-24">
                        <Input
                          type="number"
                          min={0}
                          step={1}
                          aria-label={`Response latency ${idx + 1}`}
                          value={asset.response_time_s}
                          onChange={(e) =>
                            handleAssetFieldChange(idx, 'response_time_s', e.target.value)
                          }
                        />
                      </TableCell>
                      <TableCell className="w-24">
                        <Input
                          type="number"
                          min={0.25}
                          step={0.25}
                          aria-label={`Max duration hours ${idx + 1}`}
                          value={asset.max_duration_hours}
                          onChange={(e) =>
                            handleAssetFieldChange(
                              idx,
                              'max_duration_hours',
                              e.target.value,
                            )
                          }
                        />
                      </TableCell>
                      <TableCell className="w-28">
                        <Input
                          type="number"
                          step={0.005}
                          aria-label={`Marginal cost ${idx + 1}`}
                          value={asset.marginal_activation_cost_eur_per_kwh}
                          onChange={(e) =>
                            handleAssetFieldChange(
                              idx,
                              'marginal_activation_cost_eur_per_kwh',
                              e.target.value,
                            )
                          }
                        />
                      </TableCell>
                      <TableCell>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          aria-label={`Remove ${asset.asset_id}`}
                          disabled={editableAssets.length <= 1}
                          onClick={() => handleRemoveAsset(idx)}
                        >
                          <TrashWorkbenchIcon className="size-4" aria-hidden="true" />
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
