'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { DashboardPageShell } from '@/components/layout'
import { EChartsBase } from '@/components/charts/echarts-base'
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
  CheckWorkbenchIcon,
  CommunityEnvIcon,
  CompareRunsIcon,
  Field,
  FieldLabel,
  Input,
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
  WarningWorkbenchIcon,
} from '@/components/ui'
import {
  getEnvironments,
  simulateP2PAuction,
  simulateTariffFairness,
  type Environment,
  type HydratedEnvironmentProvenance,
  type P2PAuctionResponse,
  type P2PMechanism,
  type TariffFairnessResponse,
} from '@/lib/api'
import type { TariffType } from '@/lib/api/community-markets'
import {
  MECHANISM_LABELS,
  P2P_PRESETS,
  TARIFF_LABELS,
  TARIFF_PRESETS,
} from './community-markets-presets'

function formatEur(value: number): string {
  return `EUR ${value.toFixed(2)}`
}

function formatNum(value: number, digits = 2): string {
  return value.toFixed(digits)
}

function parseFiniteOrFallback(raw: string, fallback: number): number {
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : fallback
}

function ProvenanceBanner({
  provenance,
}: {
  provenance: HydratedEnvironmentProvenance | null
}) {
  if (!provenance) return null
  return (
    <Alert variant="info" data-testid="environment-provenance-banner">
      <CommunityEnvIcon aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <AlertTitle>
          Hydrated from Environment #{provenance.environment_id}: {provenance.environment_name} ({provenance.country})
        </AlertTitle>
        <AlertDescription>
          Matched {provenance.hydrated_participant_count} participants from {provenance.buildings_found} buildings and{' '}
          {provenance.assets_found} assets ({provenance.prosumer_count} PV-equipped prosumers detected in DB).
        </AlertDescription>
      </div>
    </Alert>
  )
}

export function CommunityMarketsWorkbench() {
  const { data: session, status: sessionStatus } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<'p2p' | 'tariff'>('p2p')

  // Optional DB environment hydration
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')

  // P2P Auction state
  const [p2pPresetId, setP2pPresetId] = useState<string>(P2P_PRESETS[0].id)
  const [mechanism, setMechanism] = useState<P2PMechanism>('uniform')
  const [retailPrice, setRetailPrice] = useState<string>('0.32')
  const [feedInTariff, setFeedInTariff] = useState<string>('0.08')
  const [kFactor, setKFactor] = useState<string>('0.5')
  const [compareAllMechanisms, setCompareAllMechanisms] = useState<boolean>(true)
  const [p2pResult, setP2pResult] = useState<P2PAuctionResponse | null>(null)
  const [p2pLoading, setP2pLoading] = useState<boolean>(false)
  const [p2pError, setP2pError] = useState<string | null>(null)
  const [p2pInitialized, setP2pInitialized] = useState<boolean>(false)

  // Tariff Fairness state
  const [tariffPresetId, setTariffPresetId] = useState<string>(TARIFF_PRESETS[0].id)
  const [dsoRevenueReq, setDsoRevenueReq] = useState<string>('1200')
  const [benchmarkTariff, setBenchmarkTariff] = useState<TariffType>('coincident_peak_capacity')
  const [twoPartFixedShare, setTwoPartFixedShare] = useState<string>('0.4')
  const [includeCooperative, setIncludeCooperative] = useState<boolean>(true)
  const [tariffResult, setTariffResult] = useState<TariffFairnessResponse | null>(null)
  const [tariffLoading, setTariffLoading] = useState<boolean>(false)
  const [tariffError, setTariffError] = useState<string | null>(null)
  const [tariffInitialized, setTariffInitialized] = useState<boolean>(false)

  const selectedP2PPreset = useMemo(
    () => P2P_PRESETS.find((p) => p.id === p2pPresetId) ?? P2P_PRESETS[0],
    [p2pPresetId],
  )
  const selectedTariffPreset = useMemo(
    () => TARIFF_PRESETS.find((p) => p.id === tariffPresetId) ?? TARIFF_PRESETS[0],
    [tariffPresetId],
  )

  const parsedEnvironmentId = useMemo(() => {
    if (selectedEnvId === 'none') return undefined
    const id = Number(selectedEnvId)
    return Number.isInteger(id) && id > 0 ? id : undefined
  }, [selectedEnvId])

  // Load owned DB environments (StrictMode-safe with cancelled cleanup)
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        if (!cancelled) setEnvironments([])
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const handleSelectP2PPreset = useCallback((nextId: string) => {
    setP2pPresetId(nextId)
    const preset = P2P_PRESETS.find((p) => p.id === nextId)
    if (!preset) return
    setMechanism(preset.payload.mechanism ?? 'uniform')
    if (typeof preset.payload.retail_price_eur_per_kwh === 'number') {
      setRetailPrice(String(preset.payload.retail_price_eur_per_kwh))
    }
    if (typeof preset.payload.feed_in_tariff_eur_per_kwh === 'number') {
      setFeedInTariff(String(preset.payload.feed_in_tariff_eur_per_kwh))
    }
    setKFactor(String(preset.payload.k_factor ?? 0.5))
  }, [])

  const handleSelectTariffPreset = useCallback((nextId: string) => {
    setTariffPresetId(nextId)
    const preset = TARIFF_PRESETS.find((p) => p.id === nextId)
    if (!preset) return
    setDsoRevenueReq(String(preset.payload.dso_revenue_requirement_eur))
    setBenchmarkTariff(preset.payload.benchmark_tariff ?? 'coincident_peak_capacity')
    setTwoPartFixedShare(String(preset.payload.two_part_fixed_share ?? 0.4))
    setIncludeCooperative(preset.payload.include_cooperative_allocation ?? true)
  }, [])

  const runP2P = useCallback(async () => {
    if (!token) return
    setP2pLoading(true)
    setP2pError(null)
    try {
      const retail = parseFiniteOrFallback(retailPrice, 0.32)
      const fit = parseFiniteOrFallback(feedInTariff, 0.08)
      const k = Math.min(1, Math.max(0, parseFiniteOrFallback(kFactor, 0.5)))
      const response = await simulateP2PAuction(token, {
        ...selectedP2PPreset.payload,
        environment_id: parsedEnvironmentId,
        mechanism,
        retail_price_eur_per_kwh: retail,
        feed_in_tariff_eur_per_kwh: fit,
        k_factor: k,
        compare_all_mechanisms: compareAllMechanisms,
      })
      setP2pResult(response)
    } catch (err) {
      setP2pError(err instanceof Error ? err.message : 'Failed to run P2P double auction')
    } finally {
      setP2pLoading(false)
    }
  }, [
    token,
    retailPrice,
    feedInTariff,
    kFactor,
    selectedP2PPreset,
    parsedEnvironmentId,
    mechanism,
    compareAllMechanisms,
  ])

  const runTariff = useCallback(async () => {
    if (!token) return
    setTariffLoading(true)
    setTariffError(null)
    try {
      const rev = Math.max(0, parseFiniteOrFallback(dsoRevenueReq, 1200))
      const fixedShare = Math.min(1, Math.max(0, parseFiniteOrFallback(twoPartFixedShare, 0.4)))
      const response = await simulateTariffFairness(token, {
        ...selectedTariffPreset.payload,
        environment_id: parsedEnvironmentId,
        dso_revenue_requirement_eur: rev,
        benchmark_tariff: benchmarkTariff,
        two_part_fixed_share: fixedShare,
        include_cooperative_allocation:
          includeCooperative && selectedTariffPreset.payload.customers.length <= 12,
      })
      setTariffResult(response)
    } catch (err) {
      setTariffError(
        err instanceof Error ? err.message : 'Failed to run tariff fairness comparison',
      )
    } finally {
      setTariffLoading(false)
    }
  }, [
    token,
    dsoRevenueReq,
    twoPartFixedShare,
    selectedTariffPreset,
    parsedEnvironmentId,
    benchmarkTariff,
    includeCooperative,
  ])

  // Auto-run initial P2P preset once token is ready (StrictMode-safe)
  useEffect(() => {
    if (!token || p2pInitialized) return
    let cancelled = false
    void (async () => {
      try {
        const res = await simulateP2PAuction(token, selectedP2PPreset.payload)
        if (!cancelled) {
          setP2pResult(res)
          setP2pInitialized(true)
        }
      } catch (err) {
        if (!cancelled) {
          setP2pError(err instanceof Error ? err.message : 'Failed to run P2P double auction')
          setP2pInitialized(true)
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [token, p2pInitialized, selectedP2PPreset])

  // Auto-run initial Tariff Fairness preset when user opens Tariff tab (StrictMode-safe)
  useEffect(() => {
    if (!token || activeTab !== 'tariff' || tariffInitialized) return
    let cancelled = false
    void (async () => {
      try {
        const res = await simulateTariffFairness(token, selectedTariffPreset.payload)
        if (!cancelled) {
          setTariffResult(res)
          setTariffInitialized(true)
        }
      } catch (err) {
        if (!cancelled) {
          setTariffError(
            err instanceof Error ? err.message : 'Failed to run tariff fairness comparison',
          )
          setTariffInitialized(true)
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [token, activeTab, tariffInitialized, selectedTariffPreset])

  // ─── ECharts Options ───────────────────────────────────────────────────────

  const p2pAgentChartOption = useMemo<EChartsOption>(() => {
    if (!p2pResult) return {}
    const labels = p2pResult.agent_summaries.map((a) => a.label)
    const baselineBills = p2pResult.agent_summaries.map((a) =>
      Number(a.baseline_bill_eur.toFixed(2)),
    )
    const p2pBills = p2pResult.agent_summaries.map((a) => Number(a.p2p_bill_eur.toFixed(2)))
    const savings = p2pResult.agent_summaries.map((a) =>
      Number(a.bill_savings_eur.toFixed(2)),
    )
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: {
        top: 0,
        textStyle: { color: chartTheme.axisColor, fontSize: 11 },
      },
      grid: { top: 38, right: 20, bottom: 56, left: 56 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, rotate: 16, fontSize: 11 },
      },
      yAxis: {
        type: 'value',
        name: 'EUR',
        nameTextStyle: { color: chartTheme.axisColor, fontSize: 11 },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Retail / FiT Baseline Bill',
          type: 'bar',
          data: baselineBills,
          itemStyle: { color: chartTheme.status.gray, borderRadius: [3, 3, 0, 0] },
        },
        {
          name: 'P2P Market Bill',
          type: 'bar',
          data: p2pBills,
          itemStyle: { color: chartTheme.status.blue, borderRadius: [3, 3, 0, 0] },
        },
        {
          name: 'Bill Savings',
          type: 'bar',
          data: savings,
          itemStyle: { color: chartTheme.success, borderRadius: [3, 3, 0, 0] },
        },
      ],
    }
  }, [p2pResult, chartTheme])

  const tariffParetoChartOption = useMemo<EChartsOption>(() => {
    if (!tariffResult) return {}
    const frontierData = tariffResult.scorecard
      .filter((row) => row.is_pareto_optimal)
      .map((row) => ({
        name: TARIFF_LABELS[row.tariff_type],
        value: [
          Number(row.abs_cross_subsidy_eur.toFixed(2)),
          Number(row.gini_coefficient.toFixed(4)),
          Number(row.deadweight_loss_eur.toFixed(2)),
        ],
      }))
    const dominatedData = tariffResult.scorecard
      .filter((row) => !row.is_pareto_optimal)
      .map((row) => ({
        name: TARIFF_LABELS[row.tariff_type],
        value: [
          Number(row.abs_cross_subsidy_eur.toFixed(2)),
          Number(row.gini_coefficient.toFixed(4)),
          Number(row.deadweight_loss_eur.toFixed(2)),
        ],
      }))

    return {
      tooltip: {
        trigger: 'item',
        formatter: (params: unknown) => {
          const item = params as { name?: string; value?: number[]; seriesName?: string }
          const v = item.value ?? [0, 0, 0]
          return [
            `<strong>${item.name ?? ''}</strong> (${item.seriesName ?? ''})`,
            `|Cross-Subsidy|: EUR ${v[0]?.toFixed(2) ?? '0.00'}`,
            `Gini Coefficient: ${v[1]?.toFixed(4) ?? '0.0000'}`,
            `Deadweight Loss: EUR ${v[2]?.toFixed(2) ?? '0.00'}`,
          ].join('<br/>')
        },
      },
      legend: {
        top: 0,
        textStyle: { color: chartTheme.axisColor, fontSize: 11 },
      },
      grid: { top: 38, right: 28, bottom: 44, left: 60 },
      xAxis: {
        type: 'value',
        name: '|Cross-Subsidy to Prosumers| (EUR)',
        nameLocation: 'middle',
        nameGap: 28,
        nameTextStyle: { color: chartTheme.axisColor, fontSize: 11 },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      yAxis: {
        type: 'value',
        name: 'Gini Coefficient',
        nameTextStyle: { color: chartTheme.axisColor, fontSize: 11 },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Pareto Frontier',
          type: 'scatter',
          symbolSize: 16,
          data: frontierData,
          itemStyle: { color: chartTheme.success },
          label: {
            show: true,
            position: 'top',
            formatter: '{b}',
            color: chartTheme.textColor,
            fontSize: 11,
          },
        },
        {
          name: 'Dominated',
          type: 'scatter',
          symbolSize: 13,
          data: dominatedData,
          itemStyle: { color: chartTheme.status.orange },
          label: {
            show: true,
            position: 'bottom',
            formatter: '{b}',
            color: chartTheme.axisColor,
            fontSize: 11,
          },
        },
      ],
    }
  }, [tariffResult, chartTheme])

  const cooperativeChartOption = useMemo<EChartsOption>(() => {
    const coop = tariffResult?.cooperative_allocation
    if (!tariffResult || !coop) return {}
    const playerIds = coop.player_ids
    const labels = playerIds.map((id) => tariffResult.customer_labels[id] ?? id)
    const benchBills = tariffResult.tariffs[tariffResult.benchmark_tariff]?.bills_by_customer_id ?? {}
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: {
        top: 0,
        textStyle: { color: chartTheme.axisColor, fontSize: 11 },
      },
      grid: { top: 38, right: 20, bottom: 56, left: 56 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, rotate: 16, fontSize: 11 },
      },
      yAxis: {
        type: 'value',
        name: 'Allocated Cost (EUR)',
        nameTextStyle: { color: chartTheme.axisColor, fontSize: 11 },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Shapley Value',
          type: 'bar',
          data: playerIds.map((id) => Number((coop.shapley.allocation_eur[id] ?? 0).toFixed(2))),
          itemStyle: { color: chartTheme.status.indigo, borderRadius: [3, 3, 0, 0] },
        },
        {
          name: 'Least-Core',
          type: 'bar',
          data: playerIds.map((id) =>
            Number((coop.least_core.allocation_eur[id] ?? 0).toFixed(2)),
          ),
          itemStyle: { color: chartTheme.status.cyan, borderRadius: [3, 3, 0, 0] },
        },
        ...(coop.nucleolus
          ? [
              {
                name: 'Nucleolus',
                type: 'bar' as const,
                data: playerIds.map((id) =>
                  Number((coop.nucleolus?.allocation_eur[id] ?? 0).toFixed(2)),
                ),
                itemStyle: { color: chartTheme.success, borderRadius: [3, 3, 0, 0] },
              },
            ]
          : []),
        {
          name: `Benchmark (${TARIFF_LABELS[tariffResult.benchmark_tariff]})`,
          type: 'bar',
          data: playerIds.map((id) => Number((benchBills[id] ?? 0).toFixed(2))),
          itemStyle: { color: chartTheme.status.yellow, borderRadius: [3, 3, 0, 0] },
        },
      ],
    }
  }, [tariffResult, chartTheme])

  return (
    <DashboardPageShell>
      <PageHeader
        eyebrow="LEC Market Design & Prosumer Equity"
        title="Community Markets Workbench"
        description="Simulate multi-period peer-to-peer double auctions (Uniform, Pay-as-Bid, McAfee DSIC) against retail/FiT baselines and benchmark six revenue-adequate network tariffs with exact Shapley, least-core, and nucleolus equity."
        icon={<CommunityEnvIcon aria-hidden="true" />}
        badge={<Badge variant="info">Sample scenario (labelled)</Badge>}
        actions={
          <div className="flex flex-wrap items-center gap-3">
            <div className="w-60">
              <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                <SelectTrigger aria-label="Hydrate from DB environment">
                  <SelectValue placeholder="Optional DB environment" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">No DB hydration (Preset labels)</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      #{env.id} · {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>
        }
      />

      {sessionStatus === 'unauthenticated' && (
        <Alert variant="warning">
          <WarningWorkbenchIcon aria-hidden="true" />
          <div>
            <AlertTitle>Sign in required</AlertTitle>
            <AlertDescription>
              Authenticate to execute P2P double auction and tariff fairness simulations against the API.
            </AlertDescription>
          </div>
        </Alert>
      )}

      <Tabs
        value={activeTab}
        onValueChange={(v) => setActiveTab(v === 'tariff' ? 'tariff' : 'p2p')}
      >
        <TabsList>
          <TabsTrigger value="p2p">P2P Double Auction Clearing</TabsTrigger>
          <TabsTrigger value="tariff">Network Tariff Fairness &amp; Shapley Equity</TabsTrigger>
        </TabsList>

        {/* ─── TAB 1: P2P DOUBLE AUCTION ─────────────────────────────────── */}
        <TabsContent value="p2p" className="mt-4 flex flex-col gap-6">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>P2P Auction Scenario &amp; Clearing Parameters</CardTitle>
                  <CardDescription>{selectedP2PPreset.description}</CardDescription>
                </div>
                <Badge variant="neutral">{selectedP2PPreset.badgeLabel}</Badge>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-5">
                <Field>
                  <FieldLabel>Preset Scenario</FieldLabel>
                  <Select value={p2pPresetId} onValueChange={handleSelectP2PPreset}>
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {P2P_PRESETS.map((preset) => (
                        <SelectItem key={preset.id} value={preset.id}>
                          {preset.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel>Clearing Mechanism</FieldLabel>
                  <Select
                    value={mechanism}
                    onValueChange={(val) => setMechanism(val as P2PMechanism)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="uniform">Uniform Clearing</SelectItem>
                      <SelectItem value="pay_as_bid">Pay-as-Bid (Bilateral-k)</SelectItem>
                      <SelectItem value="mcafee">McAfee (DSIC)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="p2p-retail-input">Retail Tariff (EUR/kWh)</FieldLabel>
                  <Input
                    id="p2p-retail-input"
                    type="number"
                    step="0.01"
                    min="0"
                    value={retailPrice}
                    onChange={(e) => setRetailPrice(e.target.value)}
                  />
                </Field>

                <Field>
                  <FieldLabel htmlFor="p2p-fit-input">Feed-in Tariff (EUR/kWh)</FieldLabel>
                  <Input
                    id="p2p-fit-input"
                    type="number"
                    step="0.01"
                    min="0"
                    value={feedInTariff}
                    onChange={(e) => setFeedInTariff(e.target.value)}
                  />
                </Field>

                <Field>
                  <FieldLabel htmlFor="p2p-k-input">k-Factor (0–1)</FieldLabel>
                  <Input
                    id="p2p-k-input"
                    type="number"
                    step="0.05"
                    min="0"
                    max="1"
                    value={kFactor}
                    onChange={(e) => setKFactor(e.target.value)}
                  />
                </Field>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 border-t border-(--border-subtle) pt-4">
                <Switch
                  checked={compareAllMechanisms}
                  onCheckedChange={setCompareAllMechanisms}
                  label="Benchmark Uniform, Pay-as-Bid, and McAfee side-by-side"
                />
                <Button
                  type="button"
                  onClick={() => void runP2P()}
                  disabled={!token || p2pLoading}
                >
                  {p2pLoading ? <Spinner className="mr-2 size-4" /> : null}
                  Run P2P Auction
                </Button>
              </div>
            </CardContent>
          </Card>

          {p2pError && (
            <Alert variant="danger">
              <WarningWorkbenchIcon aria-hidden="true" />
              <div>
                <AlertTitle>P2P Auction Error</AlertTitle>
                <AlertDescription>{p2pError}</AlertDescription>
              </div>
            </Alert>
          )}

          <ProvenanceBanner provenance={p2pResult?.hydrated_from_environment ?? null} />

          {p2pResult && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Community Bill Savings"
                      value={formatEur(p2pResult.community_bill_savings_eur)}
                      sublabel={`${formatNum(p2pResult.community_bill_savings_pct, 1)}% vs retail/FiT baseline (${formatEur(p2pResult.baseline_community_bill_eur)})`}
                      tone="success"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="P2P Energy Traded"
                      value={formatNum(p2pResult.total_p2p_traded_kwh, 1)}
                      unit="kWh"
                      sublabel={`${formatNum(p2pResult.local_trading_share_pct, 1)}% of baseline grid imports displaced`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Community Self-Sufficiency"
                      value={`${formatNum(p2pResult.p2p_self_sufficiency_pct, 1)}%`}
                      sublabel={`+${formatNum(p2pResult.self_sufficiency_gain_pct_pts, 1)} pct pts vs ${formatNum(p2pResult.baseline_self_sufficiency_pct, 1)}% behind-meter`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Savings Equity (Jain / Gini)"
                      value={formatNum(p2pResult.savings_jain_fairness_index, 3)}
                      sublabel={`Gini: ${formatNum(p2pResult.savings_gini_index, 3)} · Welfare: ${formatEur(p2pResult.total_social_welfare_eur)}`}
                      tone="violet"
                    />
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardContent className="flex flex-wrap items-center gap-2 p-4">
                  <Text as="span" size="xs" weight="semibold" tone="soft" className="mr-2">
                    Economic &amp; Physical Invariants:
                  </Text>
                  <Badge
                    variant={
                      p2pResult.invariants.all_periods_volume_balanced ? 'success' : 'danger'
                    }
                  >
                    <CheckWorkbenchIcon className="mr-1 size-3" aria-hidden="true" />
                    Volume Balanced (max err {p2pResult.invariants.max_volume_imbalance_kwh.toExponential(1)} kWh)
                  </Badge>
                  <Badge
                    variant={
                      p2pResult.invariants.all_periods_individually_rational
                        ? 'success'
                        : 'danger'
                    }
                  >
                    Individually Rational
                  </Badge>
                  <Badge
                    variant={
                      p2pResult.invariants.all_periods_weakly_budget_balanced
                        ? 'success'
                        : 'danger'
                    }
                  >
                    Weakly Budget Balanced
                  </Badge>
                  <Badge variant={p2pResult.invariants.mechanism_is_dsic ? 'brand' : 'neutral'}>
                    {p2pResult.invariants.mechanism_is_dsic
                      ? 'DSIC Truthful (McAfee)'
                      : `${MECHANISM_LABELS[p2pResult.mechanism] ?? p2pResult.mechanism}`}
                  </Badge>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Per-Participant Baseline vs P2P Settlement Bill</CardTitle>
                  <CardDescription>
                    Comparing grid-only retail/FiT baseline against local P2P double auction settlement ({p2pResult.horizon_periods} periods, {p2pResult.dt_hours} h MTU).
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <EChartsBase option={p2pAgentChartOption} height={320} />
                </CardContent>
              </Card>

              {p2pResult.mechanism_comparison && p2pResult.mechanism_comparison.length > 0 && (
                <Card>
                  <CardHeader>
                    <div className="flex items-center gap-2">
                      <CompareRunsIcon className="size-4 text-(--text-muted)" aria-hidden="true" />
                      <CardTitle>Side-by-Side Clearing Mechanism Benchmark</CardTitle>
                    </div>
                    <CardDescription>
                      Identical community load and PV generation profiles evaluated across Uniform, Pay-as-Bid, and McAfee mechanisms.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Mechanism</TableHead>
                          <TableHead className="text-right">Traded (kWh)</TableHead>
                          <TableHead className="text-right">P2P Bill (EUR)</TableHead>
                          <TableHead className="text-right">Savings (EUR)</TableHead>
                          <TableHead className="text-right">Savings (%)</TableHead>
                          <TableHead className="text-right">Platform Surplus</TableHead>
                          <TableHead className="text-right">Jain Equity</TableHead>
                          <TableHead>Truthfulness</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {p2pResult.mechanism_comparison.map((row) => (
                          <TableRow key={row.mechanism}>
                            <TableCell className="font-medium">
                              {MECHANISM_LABELS[row.mechanism] ?? row.mechanism}
                              {row.mechanism === p2pResult.mechanism ? (
                                <Badge variant="brand" className="ml-2">
                                  Active
                                </Badge>
                              ) : null}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatNum(row.total_p2p_traded_kwh, 2)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatEur(row.p2p_community_bill_eur)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums text-(--success-foreground)">
                              {formatEur(row.community_bill_savings_eur)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatNum(row.community_bill_savings_pct, 1)}%
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatEur(row.total_platform_budget_surplus_eur)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatNum(row.savings_jain_fairness_index, 3)}
                            </TableCell>
                            <TableCell>
                              <Badge variant={row.mechanism_is_dsic ? 'success' : 'neutral'}>
                                {row.mechanism_is_dsic
                                  ? `DSIC (${row.trade_reduced_periods} reduced)`
                                  : 'Non-DSIC'}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </CardContent>
                </Card>
              )}

              <Card>
                <CardHeader>
                  <CardTitle>Participant Settlement Breakdown</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Participant</TableHead>
                        <TableHead className="text-right">Load (kWh)</TableHead>
                        <TableHead className="text-right">Gen (kWh)</TableHead>
                        <TableHead className="text-right">P2P Buy (kWh)</TableHead>
                        <TableHead className="text-right">P2P Sell (kWh)</TableHead>
                        <TableHead className="text-right">Baseline Bill</TableHead>
                        <TableHead className="text-right">P2P Bill</TableHead>
                        <TableHead className="text-right">Bill Savings</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {p2pResult.agent_summaries.map((agent) => (
                        <TableRow key={agent.agent_id}>
                          <TableCell>
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="font-medium">{agent.label}</span>
                              {agent.has_pv ? <Badge variant="pv_generation">PV</Badge> : null}
                              {agent.has_ev ? <Badge variant="electric_demand">EV</Badge> : null}
                              {agent.has_heat_pump ? (
                                <Badge variant="heat_demand">HP</Badge>
                              ) : null}
                            </div>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(agent.total_load_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(agent.total_generation_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(agent.p2p_bought_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(agent.p2p_sold_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(agent.baseline_bill_eur)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(agent.p2p_bill_eur)}
                          </TableCell>
                          <TableCell className="text-right font-medium tabular-nums text-(--success-foreground)">
                            {formatEur(agent.bill_savings_eur)}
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

        {/* ─── TAB 2: NETWORK TARIFF FAIRNESS & SHAPLEY EQUITY ──────────── */}
        <TabsContent value="tariff" className="mt-4 flex flex-col gap-6">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Network Tariff Design &amp; Cooperative Equity Parameters</CardTitle>
                  <CardDescription>{selectedTariffPreset.description}</CardDescription>
                </div>
                <Badge variant="neutral">{selectedTariffPreset.badgeLabel}</Badge>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel>Preset Feeder</FieldLabel>
                  <Select value={tariffPresetId} onValueChange={handleSelectTariffPreset}>
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {TARIFF_PRESETS.map((preset) => (
                        <SelectItem key={preset.id} value={preset.id}>
                          {preset.name}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="tariff-dso-rev-input">
                    DSO Revenue Requirement (EUR)
                  </FieldLabel>
                  <Input
                    id="tariff-dso-rev-input"
                    type="number"
                    step="50"
                    min="0"
                    value={dsoRevenueReq}
                    onChange={(e) => setDsoRevenueReq(e.target.value)}
                  />
                </Field>

                <Field>
                  <FieldLabel>Cost-Reflective Benchmark</FieldLabel>
                  <Select
                    value={benchmarkTariff}
                    onValueChange={(val) => setBenchmarkTariff(val as TariffType)}
                  >
                    <SelectTrigger>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="coincident_peak_capacity">
                        Coincident-Peak Capacity
                      </SelectItem>
                      <SelectItem value="non_coincident_capacity">
                        Non-Coincident Capacity
                      </SelectItem>
                      <SelectItem value="volumetric_gross">Volumetric (Gross)</SelectItem>
                      <SelectItem value="two_part">Two-Part (Fixed + Var)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="tariff-fixed-share-input">
                    Two-Part Fixed Share (0–1)
                  </FieldLabel>
                  <Input
                    id="tariff-fixed-share-input"
                    type="number"
                    step="0.05"
                    min="0"
                    max="1"
                    value={twoPartFixedShare}
                    onChange={(e) => setTwoPartFixedShare(e.target.value)}
                  />
                </Field>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 border-t border-(--border-subtle) pt-4">
                <Switch
                  checked={includeCooperative}
                  onCheckedChange={setIncludeCooperative}
                  disabled={selectedTariffPreset.payload.customers.length > 12}
                  label="Compute exact Shapley, least-core, and nucleolus allocation (bounded to N ≤ 12)"
                />
                <Button
                  type="button"
                  onClick={() => void runTariff()}
                  disabled={!token || tariffLoading}
                >
                  {tariffLoading ? <Spinner className="mr-2 size-4" /> : null}
                  Run Tariff Fairness Analysis
                </Button>
              </div>
            </CardContent>
          </Card>

          {tariffError && (
            <Alert variant="danger">
              <WarningWorkbenchIcon aria-hidden="true" />
              <div>
                <AlertTitle>Tariff Fairness Error</AlertTitle>
                <AlertDescription>{tariffError}</AlertDescription>
              </div>
            </Alert>
          )}

          <ProvenanceBanner provenance={tariffResult?.hydrated_from_environment ?? null} />

          {tariffResult && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="DSO Revenue Recovery"
                      value={formatEur(tariffResult.dso_revenue_requirement_eur)}
                      sublabel={
                        tariffResult.all_revenue_adequate
                          ? `All ${tariffResult.scorecard.length} tariffs revenue-adequate`
                          : 'Revenue mismatch detected'
                      }
                      tone={tariffResult.all_revenue_adequate ? 'success' : 'danger'}
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Pareto-Optimal Tariffs"
                      value={`${tariffResult.pareto_frontier.length} / ${tariffResult.scorecard.length}`}
                      sublabel={`Dominated: ${tariffResult.dominated_tariffs.length}`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Cooperation Savings"
                      value={
                        tariffResult.cooperative_allocation
                          ? formatEur(
                              tariffResult.cooperative_allocation.cooperation_savings_eur,
                            )
                          : 'Disabled'
                      }
                      sublabel={
                        tariffResult.cooperative_allocation
                          ? `Standalone ${formatEur(tariffResult.cooperative_allocation.standalone_total_cost_eur)} vs Grand ${formatEur(tariffResult.cooperative_allocation.grand_coalition_cost_eur)}`
                          : 'Enable cooperative game (N ≤ 12)'
                      }
                      tone="blue"
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Cooperative Core Stability"
                      value={
                        tariffResult.cooperative_allocation
                          ? tariffResult.cooperative_allocation.core_is_nonempty
                            ? 'Non-Empty Core'
                            : 'Empty Core'
                          : 'N/A'
                      }
                      sublabel={
                        tariffResult.cooperative_allocation
                          ? `${tariffResult.cooperative_allocation.coalition_count} coalitions enumerated`
                          : 'Not computed'
                      }
                      tone={
                        tariffResult.cooperative_allocation?.core_is_nonempty
                          ? 'success'
                          : 'warning'
                      }
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                <Card>
                  <CardHeader>
                    <CardTitle>Tariff Equity vs Cross-Subsidy Pareto Frontier</CardTitle>
                    <CardDescription>
                      Lower-left minimizes both cross-subsidy magnitude (relative to{' '}
                      {TARIFF_LABELS[tariffResult.benchmark_tariff]}) and Gini inequality.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <EChartsBase option={tariffParetoChartOption} height={320} />
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle>Exact Cooperative Cost Allocation vs Benchmark</CardTitle>
                    <CardDescription>
                      Shapley value, least-core, and lexicographic nucleolus shares vs benchmark network tariff bills.
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    {tariffResult.cooperative_allocation ? (
                      <EChartsBase option={cooperativeChartOption} height={320} />
                    ) : (
                      <div className="flex h-[320px] items-center justify-center">
                        <Text tone="muted" size="sm">
                          Enable exact cooperative allocation (N ≤ 12) to view Shapley, least-core, and nucleolus shares.
                        </Text>
                      </div>
                    )}
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Network Tariff Multi-Objective Scorecard</CardTitle>
                  <CardDescription>
                    Cross-subsidy measured against {TARIFF_LABELS[tariffResult.benchmark_tariff]}. Positive cross-subsidy indicates prosumers pay less than their benchmark cost share.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Tariff Structure</TableHead>
                        <TableHead>Revenue</TableHead>
                        <TableHead className="text-right">Gini</TableHead>
                        <TableHead className="text-right">Jain</TableHead>
                        <TableHead className="text-right">Kakwani</TableHead>
                        <TableHead className="text-right">Cross-Subsidy</TableHead>
                        <TableHead className="text-right">DWL (EUR)</TableHead>
                        <TableHead>Core</TableHead>
                        <TableHead>Pareto</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {tariffResult.scorecard.map((row) => (
                        <TableRow key={row.tariff_type}>
                          <TableCell className="font-medium">
                            {TARIFF_LABELS[row.tariff_type]}
                          </TableCell>
                          <TableCell>
                            <Badge variant={row.revenue_adequate ? 'success' : 'danger'}>
                              {row.revenue_adequate ? 'Adequate' : 'Mismatch'}
                            </Badge>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(row.gini_coefficient, 3)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(row.jains_fairness_index, 3)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {row.kakwani_progressivity_index != null
                              ? formatNum(row.kakwani_progressivity_index, 3)
                              : '—'}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(row.cross_subsidy_to_prosumers_eur)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(row.deadweight_loss_eur)}
                          </TableCell>
                          <TableCell>
                            {row.is_in_core === null ? (
                              <Badge variant="neutral">N/A</Badge>
                            ) : (
                              <Badge variant={row.is_in_core ? 'success' : 'warning'}>
                                {row.is_in_core ? 'In Core' : 'Outside'}
                              </Badge>
                            )}
                          </TableCell>
                          <TableCell>
                            <Badge variant={row.is_pareto_optimal ? 'brand' : 'neutral'}>
                              {row.is_pareto_optimal ? 'Frontier' : 'Dominated'}
                            </Badge>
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
    </DashboardPageShell>
  )
}
