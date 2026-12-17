'use client'

import { useEffect, useMemo, useState } from 'react'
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
  CardStat,
  CardTitle,
  Field,
  FieldLabel,
  Input,
  MonitoringWorkbenchIcon,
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
} from '@/components/ui'
import { useChartTheme } from '@/hooks/use-chart-theme'
import {
  computeElccSynergy,
  computeLdesDunkelflaute,
  computeTelemetryIntegrity,
  computeWindIec61400,
  getEnvironments,
  type ElccSynergyResponse,
  type Environment,
  type LdesDunkelflauteResponse,
  type LdesTechnology,
  type TelemetryIntegrityResponse,
  type WindIec61400Response,
} from '@/lib/api'
import type { EnvironmentHydrationMetadata } from '@/lib/api/system-adequacy'
import {
  buildElccPreset,
  buildLdesPreset,
  buildTelemetryPreset,
  buildWindPreset,
} from './system-adequacy-presets'

type StudioTab = 'elcc' | 'ldes' | 'wind' | 'telemetry'

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === 'AbortError'
}

function fmt(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function ProvenanceBanner({
  metadata,
}: {
  metadata: EnvironmentHydrationMetadata | null
}) {
  if (!metadata) return null
  return (
    <Alert variant="info" data-testid="hydration-provenance-banner">
      <AlertTitle>
        Hydrated from DB environment #{metadata.environment_id}: {metadata.environment_name} ({metadata.country})
      </AlertTitle>
      <AlertDescription>
        Site inventory: PV {fmt(metadata.solar_pv_kw, 1)} kW ({fmt(metadata.solar_pv_mw, 3)} MW,{' '}
        {metadata.pv_asset_count} assets) · BESS {fmt(metadata.battery_power_kw, 1)} kW /{' '}
        {fmt(metadata.battery_energy_kwh, 1)} kWh ({fmt(metadata.battery_power_mw, 3)} MW /{' '}
        {fmt(metadata.battery_energy_mwh, 3)} MWh, {metadata.battery_asset_count} assets)
        {metadata.transformer_capacity_kw != null
          ? ` · LEC transformer ${fmt(metadata.transformer_capacity_kw, 1)} kW (${fmt(metadata.transformer_capacity_mw, 3)} MW)`
          : ''}
        {metadata.applied_fields.length > 0
          ? ` · Auto-applied fields: ${metadata.applied_fields.join(', ')}`
          : ' · Ownership verified (explicit scenario overrides retained)'}
      </AlertDescription>
    </Alert>
  )
}

export function SystemAdequacyWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('elcc')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [runNonce, setRunNonce] = useState<number>(0)

  // Tab 1: ELCC controls & state
  const [elccCountry, setElccCountry] = useState<'NL' | 'BE' | 'FR' | 'DE' | 'SE'>('NL')
  const [elccMetric, setElccMetric] = useState<'lole' | 'eens'>('lole')
  const [elccDispatchMode, setElccDispatchMode] = useState<'optimal' | 'greedy'>('optimal')
  const [elccBessDurationH, setElccBessDurationH] = useState<number>(4)
  const [elccResult, setElccResult] = useState<ElccSynergyResponse | null>(null)
  const [elccLoadedKey, setElccLoadedKey] = useState<string | null>(null)
  const [elccError, setElccError] = useState<string | null>(null)

  // Tab 2: LDES controls & state
  const [ldesTech, setLdesTech] = useState<LdesTechnology>('phs')
  const [ldesImportLimitMw, setLdesImportLimitMw] = useState<number>(60)
  const [ldesResult, setLdesResult] = useState<LdesDunkelflauteResponse | null>(null)
  const [ldesLoadedKey, setLdesLoadedKey] = useState<string | null>(null)
  const [ldesError, setLdesError] = useState<string | null>(null)

  // Tab 3: Wind controls & state
  const [windTurbineCount, setWindTurbineCount] = useState<number>(3)
  const [windTerrain, setWindTerrain] = useState<'onshore' | 'offshore'>('onshore')
  const [windCurtailmentKw, setWindCurtailmentKw] = useState<string>('7500')
  const [windResult, setWindResult] = useState<WindIec61400Response | null>(null)
  const [windLoadedKey, setWindLoadedKey] = useState<string | null>(null)
  const [windError, setWindError] = useState<string | null>(null)

  // Tab 4: Telemetry controls & state
  const [telemetryMode, setTelemetryMode] = useState<'clean' | 'stealth_drift' | 'kcl_spike'>(
    'stealth_drift',
  )
  const [telemetryResult, setTelemetryResult] = useState<TelemetryIntegrityResponse | null>(null)
  const [telemetryLoadedKey, setTelemetryLoadedKey] = useState<string | null>(null)
  const [telemetryError, setTelemetryError] = useState<string | null>(null)

  const environmentId = useMemo<number | null>(() => {
    if (selectedEnvId === 'none') return null
    const parsed = Number.parseInt(selectedEnvId, 10)
    return Number.isInteger(parsed) && parsed > 0 ? parsed : null
  }, [selectedEnvId])

  // Load user's DB environments once authenticated (StrictMode-safe cleanup)
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        // Non-blocking: presets remain fully functional without DB environments
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const elccRequestKey = `${environmentId ?? 'none'}:${elccCountry}:${elccMetric}:${elccDispatchMode}:${elccBessDurationH}:${runNonce}`
  const ldesRequestKey = `${environmentId ?? 'none'}:${ldesTech}:${ldesImportLimitMw}:${runNonce}`
  const windRequestKey = `${environmentId ?? 'none'}:${windTurbineCount}:${windTerrain}:${windCurtailmentKw}:${runNonce}`
  const telemetryRequestKey = `${environmentId ?? 'none'}:${telemetryMode}:${runNonce}`

  const elccLoading = Boolean(token) && activeTab === 'elcc' && elccLoadedKey !== elccRequestKey
  const ldesLoading = Boolean(token) && activeTab === 'ldes' && ldesLoadedKey !== ldesRequestKey
  const windLoading = Boolean(token) && activeTab === 'wind' && windLoadedKey !== windRequestKey
  const telemetryLoading =
    Boolean(token) && activeTab === 'telemetry' && telemetryLoadedKey !== telemetryRequestKey

  // Tab 1 effect: ELCC Portfolio Synergy
  useEffect(() => {
    if (!token || activeTab !== 'elcc') return
    let cancelled = false
    const controller = new AbortController()
    const payload = buildElccPreset({
      environmentId,
      countryCode: elccCountry,
      metric: elccMetric,
      dispatchMode: elccDispatchMode,
      bessDurationHours: elccBessDurationH,
    })

    computeElccSynergy(token, payload, controller.signal)
      .then((res) => {
        if (!cancelled) {
          setElccResult(res)
          setElccError(null)
          setElccLoadedKey(elccRequestKey)
        }
      })
      .catch((err: unknown) => {
        if (cancelled || isAbortError(err)) return
        setElccError(err instanceof Error ? err.message : 'ELCC calculation failed')
        setElccLoadedKey(elccRequestKey)
      })

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [
    token,
    activeTab,
    environmentId,
    elccCountry,
    elccMetric,
    elccDispatchMode,
    elccBessDurationH,
    elccRequestKey,
  ])

  // Tab 2 effect: Multi-Week LDES Dunkelflaute
  useEffect(() => {
    if (!token || activeTab !== 'ldes') return
    let cancelled = false
    const controller = new AbortController()
    const payload = buildLdesPreset({
      environmentId,
      technology: ldesTech,
      gridImportLimitMw: ldesImportLimitMw,
    })

    computeLdesDunkelflaute(token, payload, controller.signal)
      .then((res) => {
        if (!cancelled) {
          setLdesResult(res)
          setLdesError(null)
          setLdesLoadedKey(ldesRequestKey)
        }
      })
      .catch((err: unknown) => {
        if (cancelled || isAbortError(err)) return
        setLdesError(err instanceof Error ? err.message : 'LDES dispatch failed')
        setLdesLoadedKey(ldesRequestKey)
      })

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [token, activeTab, environmentId, ldesTech, ldesImportLimitMw, ldesRequestKey])

  // Tab 3 effect: IEC 61400 Wind Yield
  useEffect(() => {
    if (!token || activeTab !== 'wind') return
    let cancelled = false
    const controller = new AbortController()
    const parsedCurt = Number.parseFloat(windCurtailmentKw)
    const curtailmentLimitKw =
      windCurtailmentKw.trim() !== '' && Number.isFinite(parsedCurt) && parsedCurt >= 0
        ? parsedCurt
        : null
    const payload = buildWindPreset({
      environmentId,
      turbineCount: windTurbineCount,
      terrain: windTerrain,
      curtailmentLimitKw,
    })

    computeWindIec61400(token, payload, controller.signal)
      .then((res) => {
        if (!cancelled) {
          setWindResult(res)
          setWindError(null)
          setWindLoadedKey(windRequestKey)
        }
      })
      .catch((err: unknown) => {
        if (cancelled || isAbortError(err)) return
        setWindError(err instanceof Error ? err.message : 'Wind yield simulation failed')
        setWindLoadedKey(windRequestKey)
      })

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [
    token,
    activeTab,
    environmentId,
    windTurbineCount,
    windTerrain,
    windCurtailmentKw,
    windRequestKey,
  ])

  // Tab 4 effect: IEC 62351 Telemetry Integrity
  useEffect(() => {
    if (!token || activeTab !== 'telemetry') return
    let cancelled = false
    const controller = new AbortController()
    const payload = buildTelemetryPreset({
      environmentId,
      mode: telemetryMode,
    })

    computeTelemetryIntegrity(token, payload, controller.signal)
      .then((res) => {
        if (!cancelled) {
          setTelemetryResult(res)
          setTelemetryError(null)
          setTelemetryLoadedKey(telemetryRequestKey)
        }
      })
      .catch((err: unknown) => {
        if (cancelled || isAbortError(err)) return
        setTelemetryError(
          err instanceof Error ? err.message : 'Telemetry integrity audit failed',
        )
        setTelemetryLoadedKey(telemetryRequestKey)
      })

    return () => {
      cancelled = true
      controller.abort()
    }
  }, [token, activeTab, environmentId, telemetryMode, telemetryRequestKey])

  // ── Chart Options ──────────────────────────────────────────────────────────

  const elccChartOption = useMemo<EChartsOption>(() => {
    if (!elccResult) return {}
    const categories = ['PV Standalone', 'Wind Standalone', 'BESS Standalone', 'Sum Standalone', 'Combined Portfolio']
    const values = [
      elccResult.standalone_elcc_mw.pv ?? 0,
      elccResult.standalone_elcc_mw.wind ?? 0,
      elccResult.standalone_elcc_mw.bess ?? 0,
      elccResult.sum_standalone_elcc_mw,
      elccResult.portfolio_elcc_mw,
    ]
    const colors = [
      chartTheme.node.pv,
      chartTheme.status.cyan,
      chartTheme.node.bess,
      chartTheme.status.gray,
      chartTheme.accent,
    ]
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { left: 56, right: 24, top: 28, bottom: 44 },
      xAxis: {
        type: 'category',
        data: categories,
        axisLabel: { color: chartTheme.axisColor, fontSize: 11 },
      },
      yAxis: {
        type: 'value',
        name: 'Firm Capacity (MW)',
        nameTextStyle: { color: chartTheme.axisColor },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'ELCC (MW)',
          type: 'bar',
          barMaxWidth: 48,
          data: values.map((v, idx) => ({
            value: Number(v.toFixed(2)),
            itemStyle: { color: colors[idx], borderRadius: [6, 6, 0, 0] },
          })),
        },
      ],
    }
  }, [elccResult, chartTheme])

  const ldesChartOption = useMemo<EChartsOption>(() => {
    const ts = ldesResult?.timeseries
    if (!ldesResult || !ts) return {}
    const preset = buildLdesPreset({
      environmentId,
      technology: ldesTech,
      gridImportLimitMw: ldesImportLimitMw,
    })
    const labels = ts.soc_mwh.map((_, idx) => `H${idx + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: chartTheme.softColor } },
      grid: { left: 58, right: 58, top: 56, bottom: 36 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, interval: 23 },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Stored Energy (MWh)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Price (EUR/MWh)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'LDES SoC (MWh)',
          type: 'line',
          yAxisIndex: 0,
          showSymbol: false,
          smooth: false,
          lineStyle: { width: 2, color: chartTheme.node.bess },
          areaStyle: { opacity: 0.14, color: chartTheme.node.bess },
          data: ts.soc_mwh.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'Day-Ahead Price (EUR/MWh)',
          type: 'line',
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { width: 1.5, type: 'dashed', color: chartTheme.status.emerald },
          data: preset.prices_eur_per_mwh,
        },
        {
          name: 'Unserved Load (MW)',
          type: 'bar',
          yAxisIndex: 0,
          itemStyle: { color: chartTheme.danger },
          data: (ts.unserved_load_mw ?? []).map((v) => Number(v.toFixed(2))),
        },
      ],
    }
  }, [ldesResult, environmentId, ldesTech, ldesImportLimitMw, chartTheme])

  const windChartOption = useMemo<EChartsOption>(() => {
    if (
      !windResult ||
      !windResult.gross_power_kw_series ||
      !windResult.net_power_kw_series ||
      !windResult.curtailed_power_kw_series
    ) {
      return {}
    }
    const labels = windResult.gross_power_kw_series.map((_, idx) => `H${idx + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: chartTheme.softColor } },
      grid: { left: 60, right: 24, top: 56, bottom: 36 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, interval: 5 },
      },
      yAxis: {
        type: 'value',
        name: 'Farm Power (kW)',
        nameTextStyle: { color: chartTheme.axisColor },
        axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          name: 'Gross Power (kW)',
          type: 'line',
          showSymbol: false,
          lineStyle: { width: 1.75, type: 'dashed', color: chartTheme.status.gray },
          data: windResult.gross_power_kw_series.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Net Export Power (kW)',
          type: 'line',
          showSymbol: false,
          lineStyle: { width: 2.2, color: chartTheme.status.cyan },
          areaStyle: { opacity: 0.16, color: chartTheme.status.cyan },
          data: windResult.net_power_kw_series.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Curtailed Power (kW)',
          type: 'bar',
          itemStyle: { color: chartTheme.warning },
          data: windResult.curtailed_power_kw_series.map((v) => Number(v.toFixed(1))),
        },
      ],
    }
  }, [windResult, chartTheme])

  const telemetryChartOption = useMemo<EChartsOption>(() => {
    if (!telemetryResult) return {}
    const preset = buildTelemetryPreset({ environmentId, mode: telemetryMode })
    const rawSoc = preset.e_bess_kwh ?? []
    const reconSoc = telemetryResult.reconstructed_e_bess ?? []
    const cusumSocPos = telemetryResult.statistical.cusum_pos?.soc ?? []
    const cusumKclPos = telemetryResult.statistical.cusum_pos?.kcl ?? []
    const cusumEnvelope = rawSoc.map((_, idx) =>
      Number(Math.max(cusumSocPos[idx] ?? 0, cusumKclPos[idx] ?? 0).toFixed(2)),
    )
    const labels = rawSoc.map((_, idx) => `T${idx + 1}`)

    return {
      tooltip: { trigger: 'axis' },
      legend: { top: 0, textStyle: { color: chartTheme.softColor } },
      grid: { left: 58, right: 58, top: 56, bottom: 36 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor, interval: 5 },
      },
      yAxis: [
        {
          type: 'value',
          name: 'BESS Energy (kWh)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Max CUSUM (+)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor, fontFamily: chartTheme.monoFont },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Raw Reported SoC (kWh)',
          type: 'line',
          yAxisIndex: 0,
          showSymbol: false,
          lineStyle: { width: 2, type: 'dashed', color: chartTheme.danger },
          data: rawSoc.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'Physics-Reconstructed SoC (kWh)',
          type: 'line',
          yAxisIndex: 0,
          showSymbol: false,
          lineStyle: { width: 2.2, color: chartTheme.success },
          data: reconSoc.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'CUSUM Statistic (+)',
          type: 'bar',
          yAxisIndex: 1,
          itemStyle: { color: chartTheme.warning, opacity: 0.65 },
          data: cusumEnvelope,
        },
      ],
    }
  }, [telemetryResult, environmentId, telemetryMode, chartTheme])

  const activeProvenance: EnvironmentHydrationMetadata | null =
    activeTab === 'elcc'
      ? (elccResult?.hydrated_from_environment ?? null)
      : activeTab === 'ldes'
        ? (ldesResult?.hydrated_from_environment ?? null)
        : activeTab === 'wind'
          ? (windResult?.hydrated_from_environment ?? null)
          : (telemetryResult?.hydrated_from_environment ?? null)

  return (
    <DashboardPageShell>
      <PageHeader
        eyebrow="PLANNING & ADEQUACY RESEARCH STUDIO"
        title="System Adequacy & LDES Studio"
        description="Evaluate ENTSO-E ERAA portfolio ELCC synergy, multi-week Dunkelflaute LDES dispatch vs 4h BESS, IEC 61400 wind farm yield, and pre-study IEC 62351 meter telemetry integrity."
        icon={<MonitoringWorkbenchIcon className="size-4" aria-hidden="true" />}
        badge={<Badge variant="warning">Sample scenario (labelled)</Badge>}
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
              <SelectTrigger className="w-60" aria-label="Hydrate from environment">
                <SelectValue placeholder="No DB environment (standalone)" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">Standalone labelled preset</SelectItem>
                {environments.map((env) => (
                  <SelectItem key={env.id} value={String(env.id)}>
                    #{env.id} · {env.name} ({env.country})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <Button
              type="button"
              variant="outline"
              onClick={() => setRunNonce((n) => n + 1)}
            >
              Re-run active study
            </Button>
          </div>
        }
      />

      <ProvenanceBanner metadata={activeProvenance} />

      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as StudioTab)}
        className="flex flex-col gap-5"
      >
        <TabsList className="flex flex-wrap">
          <TabsTrigger value="elcc">ERAA ELCC Synergy</TabsTrigger>
          <TabsTrigger value="ldes">Multi-Week LDES Dunkelflaute</TabsTrigger>
          <TabsTrigger value="wind">IEC 61400 Wind Yield</TabsTrigger>
          <TabsTrigger value="telemetry">IEC 62351 Telemetry Integrity</TabsTrigger>
        </TabsList>

        {/* ── Tab 1: ERAA ELCC Synergy ───────────────────────────────────────── */}
        <TabsContent value="elcc" className="flex flex-col gap-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>ENTSO-E ERAA Portfolio ELCC Synergy</CardTitle>
                  <CardDescription>
                    Quantifies exact bisected standalone vs combined PV + Wind + BESS firm capacity (MW) against a 100 MW thermal COPT fleet.
                  </CardDescription>
                </div>
                <Badge variant="warning">Sample scenario (labelled)</Badge>
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel>ERAA Country Standard</FieldLabel>
                <Select
                  value={elccCountry}
                  onValueChange={(v) =>
                    setElccCountry(v as 'NL' | 'BE' | 'FR' | 'DE' | 'SE')
                  }
                >
                  <SelectTrigger aria-label="ERAA Country Standard">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="NL">Netherlands (NL · 4h LOLE)</SelectItem>
                    <SelectItem value="BE">Belgium (BE · 3h LOLE)</SelectItem>
                    <SelectItem value="FR">France (FR · 3h LOLE)</SelectItem>
                    <SelectItem value="DE">Germany (DE · 2.77h LOLE)</SelectItem>
                    <SelectItem value="SE">Sweden (SE · 1h LOLE)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel>Adequacy Target Metric</FieldLabel>
                <Select
                  value={elccMetric}
                  onValueChange={(v) => setElccMetric(v as 'lole' | 'eens')}
                >
                  <SelectTrigger aria-label="Adequacy Target Metric">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="lole">LOLE (hours)</SelectItem>
                    <SelectItem value="eens">EENS / EUE (MWh)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel>BESS Adequacy Dispatch</FieldLabel>
                <Select
                  value={elccDispatchMode}
                  onValueChange={(v) => setElccDispatchMode(v as 'optimal' | 'greedy')}
                >
                  <SelectTrigger aria-label="BESS Adequacy Dispatch">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="optimal">Optimal peak-shaving</SelectItem>
                    <SelectItem value="greedy">Greedy dispatch</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel>BESS Duration (hours)</FieldLabel>
                <Select
                  value={String(elccBessDurationH)}
                  onValueChange={(v) => setElccBessDurationH(Number(v))}
                >
                  <SelectTrigger aria-label="BESS Duration">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="2">2h (28 MWh)</SelectItem>
                    <SelectItem value="4">4h (56 MWh)</SelectItem>
                    <SelectItem value="6">6h (84 MWh)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            </CardContent>
          </Card>

          {elccError && (
            <Alert variant="danger">
              <AlertTitle>ELCC evaluation error</AlertTitle>
              <AlertDescription>{elccError}</AlertDescription>
            </Alert>
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Combined Portfolio ELCC"
                  value={fmt(elccResult?.portfolio_elcc_mw)}
                  unit="MW"
                  sublabel={
                    elccResult
                      ? `${fmt(elccResult.portfolio_elcc_pct, 1)}% of ${fmt(elccResult.portfolio_nameplate_mw, 1)} MW nameplate`
                      : 'Running…'
                  }
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Portfolio Synergy Bonus"
                  value={
                    elccResult
                      ? `${elccResult.synergy_bonus_mw >= 0 ? '+' : ''}${fmt(elccResult.synergy_bonus_mw)}`
                      : '—'
                  }
                  unit="MW"
                  sublabel={
                    elccResult
                      ? `${fmt(elccResult.synergy_bonus_pct_of_standalone, 1)}% vs standalone sum`
                      : 'Running…'
                  }
                  tone={
                    elccResult && elccResult.synergy_bonus_mw >= 0 ? 'success' : 'warning'
                  }
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="LOLE Reduction vs Base Fleet"
                  value={fmt(elccResult?.lole_reduction_hours, 3)}
                  unit="h"
                  sublabel={
                    elccResult
                      ? `Base ${fmt(elccResult.baseline_adequacy.lole_hours, 3)}h → Portfolio ${fmt(elccResult.portfolio_adequacy.lole_hours, 3)}h`
                      : 'Running…'
                  }
                  tone="success"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="VoLL Risk Cost Avoided"
                  value={fmt(elccResult?.voll_risk_cost_savings_eur, 0)}
                  unit="EUR"
                  sublabel={
                    elccResult
                      ? `EENS reduced by ${fmt(elccResult.eens_reduction_mwh, 2)} MWh`
                      : 'Running…'
                  }
                  tone="violet"
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle>Standalone vs Combined Portfolio ELCC (MW)</CardTitle>
                  <CardDescription>
                    Comparing individual resource firm credits against joint portfolio dispatch across the 48h peak-stress horizon.
                  </CardDescription>
                </div>
                {elccLoading && <Spinner size="sm" />}
              </div>
            </CardHeader>
            <CardContent>
              <EChartsBase option={elccChartOption} height={320} loading={elccLoading} />
            </CardContent>
          </Card>
        </TabsContent>

        {/* ── Tab 2: Multi-Week LDES Dunkelflaute ────────────────────────────── */}
        <TabsContent value="ldes" className="flex flex-col gap-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Multi-Week Dunkelflaute LDES vs 4h Li-ion BESS Benchmark</CardTitle>
                  <CardDescription>
                    Exact O(T log T) Bellman DP dispatch over a 168-hour winter Dunkelflaute window with variable-head PHS, rigid-cavern A-CAES, flow, and gravity storage physics.
                  </CardDescription>
                </div>
                <Badge variant="warning">Sample scenario (labelled)</Badge>
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <Field>
                <FieldLabel>LDES Archetype</FieldLabel>
                <Select
                  value={ldesTech}
                  onValueChange={(v) => setLdesTech(v as LdesTechnology)}
                >
                  <SelectTrigger aria-label="LDES Archetype">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="phs">Pumped Hydro Storage (PHS · Variable Head)</SelectItem>
                    <SelectItem value="acaes">Adiabatic CAES (Cavern + TES)</SelectItem>
                    <SelectItem value="flow">Redox Flow Battery (Decoupled 420 MWh)</SelectItem>
                    <SelectItem value="gravity">Gravity Energy Storage (360 MWh)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel>Grid Import Cap (MW)</FieldLabel>
                <Select
                  value={String(ldesImportLimitMw)}
                  onValueChange={(v) => setLdesImportLimitMw(Number(v))}
                >
                  <SelectTrigger aria-label="Grid Import Cap">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="55">55 MW (Severe congestion)</SelectItem>
                    <SelectItem value="60">60 MW (Dunkelflaute bottleneck)</SelectItem>
                    <SelectItem value="70">70 MW (Moderate bottleneck)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <div className="flex flex-col justify-end gap-1">
                <Text size="xs" tone="soft">
                  Conservation Check (Global Energy Balance)
                </Text>
                <div>
                  <Badge
                    variant={
                      ldesResult &&
                      Math.abs(ldesResult.global_energy_balance_error_mwh) < 1e-6
                        ? 'success'
                        : 'neutral'
                    }
                  >
                    {ldesResult
                      ? `|err| = ${ldesResult.global_energy_balance_error_mwh.toExponential(2)} MWh`
                      : 'Pending'}
                  </Badge>
                </div>
              </div>
            </CardContent>
          </Card>

          {ldesError && (
            <Alert variant="danger">
              <AlertTitle>LDES dispatch error</AlertTitle>
              <AlertDescription>{ldesError}</AlertDescription>
            </Alert>
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Savings vs No Storage"
                  value={fmt(ldesResult?.cost_savings_vs_no_storage_eur, 0)}
                  unit="EUR"
                  sublabel={
                    ldesResult
                      ? `Avoided ${fmt(ldesResult.dunkelflaute_unserved_mwh_avoided, 1)} MWh unserved`
                      : 'Running…'
                  }
                  tone="success"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Delta vs Equal-Power 4h BESS"
                  value={fmt(ldesResult?.cost_savings_vs_4h_bess_eur, 0)}
                  unit="EUR"
                  sublabel={
                    ldesResult?.unserved_reduction_vs_4h_bess_mwh != null
                      ? `${fmt(ldesResult.unserved_reduction_vs_4h_bess_mwh, 1)} MWh less unserved than 4h BESS`
                      : 'Running…'
                  }
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Annualized LCOS"
                  value={fmt(ldesResult?.lcos_eur_per_mwh, 1)}
                  unit="EUR/MWh"
                  sublabel={
                    ldesResult?.realized_rte != null
                      ? `Realized RTE ${fmt(ldesResult.realized_rte * 100, 1)}%`
                      : 'Running…'
                  }
                  tone="violet"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Discharged Energy (168h)"
                  value={fmt(ldesResult?.discharged_mwh, 1)}
                  unit="MWh"
                  sublabel={
                    ldesResult
                      ? `${fmt(ldesResult.equivalent_full_cycles, 2)} equivalent full cycles`
                      : 'Running…'
                  }
                  tone="yellow"
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle>168-Hour Dunkelflaute SoC Trajectory & Price Arbitrage</CardTitle>
                  <CardDescription>
                    Pre-charging ahead of the hours 72–120 low-wind cold snap and discharging across the grid import bottleneck.
                  </CardDescription>
                </div>
                {ldesLoading && <Spinner size="sm" />}
              </div>
            </CardHeader>
            <CardContent>
              <EChartsBase option={ldesChartOption} height={330} loading={ldesLoading} />
            </CardContent>
          </Card>
        </TabsContent>

        {/* ── Tab 3: IEC 61400 Wind Yield ────────────────────────────────────── */}
        <TabsContent value="wind" className="flex flex-col gap-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>IEC 61400 Wind Farm Yield, Jensen Wake & Betz Verification</CardTitle>
                  <CardDescription>
                    Hub-height shear extrapolation, IEC 61400-12-1 air-density normalization, Jensen wake deficit, curtailment reconciliation, and Betz C_p ceiling check.
                  </CardDescription>
                </div>
                <Badge variant="warning">Sample scenario (labelled)</Badge>
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel>Turbine Count (3.0 MW · D=126m)</FieldLabel>
                <Select
                  value={String(windTurbineCount)}
                  onValueChange={(v) => setWindTurbineCount(Number(v))}
                >
                  <SelectTrigger aria-label="Turbine Count">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="1">1 turbine (3.0 MW)</SelectItem>
                    <SelectItem value="2">2 turbines (6.0 MW)</SelectItem>
                    <SelectItem value="3">3 turbines (9.0 MW)</SelectItem>
                    <SelectItem value="5">5 turbines (15.0 MW)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel>Wake & Shear Terrain</FieldLabel>
                <Select
                  value={windTerrain}
                  onValueChange={(v) => setWindTerrain(v as 'onshore' | 'offshore')}
                >
                  <SelectTrigger aria-label="Wake Terrain">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="onshore">Onshore (k = 0.075, alpha = 0.16)</SelectItem>
                    <SelectItem value="offshore">Offshore (k = 0.04, alpha = 0.11)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel>Grid Curtailment Cap (kW)</FieldLabel>
                <Input
                  type="number"
                  min={0}
                  step={500}
                  value={windCurtailmentKw}
                  onChange={(e) => setWindCurtailmentKw(e.target.value)}
                  placeholder="Optional (uses LEC transformer if blank)"
                />
              </Field>
              <div className="flex flex-col justify-end gap-1">
                <Text size="xs" tone="soft">
                  Physics & Betz Audit
                </Text>
                <div className="flex flex-wrap gap-1.5">
                  <Badge variant={windResult?.betz_compliant ? 'success' : 'warning'}>
                    {windResult?.betz_compliant ? 'Betz Cp <= 16/27 OK' : 'Pending'}
                  </Badge>
                  <Badge variant={windResult?.all_reconciled ? 'success' : 'warning'}>
                    {windResult?.all_reconciled ? 'Reconciled' : 'Pending'}
                  </Badge>
                </div>
              </div>
            </CardContent>
          </Card>

          {windError && (
            <Alert variant="danger">
              <AlertTitle>Wind simulation error</AlertTitle>
              <AlertDescription>{windError}</AlertDescription>
            </Alert>
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Net Farm Yield (48h)"
                  value={fmt(windResult?.net_energy_kwh, 0)}
                  unit="kWh"
                  sublabel={
                    windResult
                      ? `Gross ${fmt(windResult.gross_energy_kwh, 0)} kWh`
                      : 'Running…'
                  }
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Net Capacity Factor"
                  value={fmt(windResult?.capacity_factor_pct, 1)}
                  unit="%"
                  sublabel={
                    windResult
                      ? `Gross CF ${fmt(windResult.gross_capacity_factor_pct, 1)}%`
                      : 'Running…'
                  }
                  tone="success"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Jensen Wake + Curtailment Loss"
                  value={
                    windResult
                      ? fmt(windResult.wake_loss_kwh + windResult.curtailed_energy_kwh, 0)
                      : '—'
                  }
                  unit="kWh"
                  sublabel={
                    windResult
                      ? `Wake ${fmt(windResult.wake_loss_kwh, 0)} · Curtailed ${fmt(windResult.curtailed_energy_kwh, 0)} kWh`
                      : 'Running…'
                  }
                  tone="warning"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Peak Observed Power Coeff (Cp)"
                  value={fmt(windResult?.max_cp_observed, 3)}
                  sublabel={
                    windResult
                      ? `Betz ceiling ${fmt(windResult.betz_limit, 3)} · rho ${fmt(windResult.air_density_kg_m3, 3)} kg/m3`
                      : 'Running…'
                  }
                  tone="violet"
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle>Gross vs Wake-Adjusted Net Export & Curtailment (kW)</CardTitle>
                  <CardDescription>
                    Exact step-by-step energy balance: gross − wake − curtailed = net export.
                  </CardDescription>
                </div>
                {windLoading && <Spinner size="sm" />}
              </div>
            </CardHeader>
            <CardContent>
              <EChartsBase option={windChartOption} height={320} loading={windLoading} />
            </CardContent>
          </Card>
        </TabsContent>

        {/* ── Tab 4: IEC 62351 Telemetry Integrity ───────────────────────────── */}
        <TabsContent value="telemetry" className="flex flex-col gap-5">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Pre-Study DER Meter Telemetry Integrity & Physics Reconstruction</CardTitle>
                  <CardDescription>
                    Offline pre-study validation of meter archives using Kirchhoff PCC balance, BESS SoC energy conservation, chi-square bad-data tests, and two-sided Page CUSUM drift detection.
                  </CardDescription>
                </div>
                <Badge variant="warning">Sample scenario (labelled)</Badge>
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <Field>
                <FieldLabel>Injected Meter Scenario</FieldLabel>
                <Select
                  value={telemetryMode}
                  onValueChange={(v) =>
                    setTelemetryMode(v as 'clean' | 'stealth_drift' | 'kcl_spike')
                  }
                >
                  <SelectTrigger aria-label="Injected Meter Scenario">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="stealth_drift">
                      SoC Stealth Drift (+1.65 kWh/step from T20)
                    </SelectItem>
                    <SelectItem value="kcl_spike">
                      Kirchhoff PCC Meter Spike (+18 kW at T15/T16/T31)
                    </SelectItem>
                    <SelectItem value="clean">Clean Physics-Consistent Baseline</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <div className="flex flex-col justify-end gap-1">
                <Text size="xs" tone="soft">
                  Dominant Fault Classification
                </Text>
                <div>
                  <Badge
                    variant={
                      telemetryResult?.dominant_fault_overall === 'none'
                        ? 'success'
                        : 'danger'
                    }
                  >
                    {telemetryResult?.dominant_fault_overall ?? 'Pending'}
                  </Badge>
                </div>
              </div>
              <div className="flex flex-col justify-end gap-1">
                <Text size="xs" tone="soft">
                  Detection Benchmark (F1 / Recall)
                </Text>
                <Text mono size="sm">
                  {telemetryResult?.benchmark_metrics
                    ? `F1 ${fmt(telemetryResult.benchmark_metrics.f1, 2)} · Recall ${fmt(telemetryResult.benchmark_metrics.recall, 2)}`
                    : '—'}
                </Text>
              </div>
            </CardContent>
          </Card>

          {telemetryError && (
            <Alert variant="danger">
              <AlertTitle>Telemetry integrity audit error</AlertTitle>
              <AlertDescription>{telemetryError}</AlertDescription>
            </Alert>
          )}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Flagged Anomaly Steps"
                  value={telemetryResult ? String(telemetryResult.anomaly_count) : '—'}
                  unit={telemetryResult ? `/ ${telemetryResult.n_steps}` : ''}
                  sublabel={
                    telemetryResult
                      ? `${fmt(telemetryResult.anomaly_rate * 100, 1)}% of meter archive`
                      : 'Running…'
                  }
                  tone={
                    telemetryResult && telemetryResult.anomaly_count > 0
                      ? 'danger'
                      : 'success'
                  }
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="CUSUM Drift Alarms"
                  value={
                    telemetryResult
                      ? String(telemetryResult.statistical.cusum_alarm_count)
                      : '—'
                  }
                  sublabel={
                    telemetryResult
                      ? `Threshold h = ${fmt(telemetryResult.statistical.h_threshold, 1)}`
                      : 'Running…'
                  }
                  tone="warning"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Chi-Square Bad-Data Alarms"
                  value={
                    telemetryResult
                      ? String(telemetryResult.statistical.chi2_alarm_count)
                      : '—'
                  }
                  sublabel={
                    telemetryResult
                      ? `chi2 crit = ${fmt(telemetryResult.statistical.chi2_critical, 2)} (df=${telemetryResult.statistical.df})`
                      : 'Running…'
                  }
                  tone="blue"
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="pt-5">
                <CardStat
                  label="Reconstructed Fallback Steps"
                  value={
                    telemetryResult
                      ? String(
                          (telemetryResult.reconstruction?.reconstructed_step_count as
                            | number
                            | undefined) ?? telemetryResult.anomaly_count,
                        )
                      : '—'
                  }
                  sublabel="Projected onto Kirchhoff & SoC bounds"
                  tone="success"
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <div>
                  <CardTitle>Raw vs Physics-Reconstructed BESS SoC & CUSUM Envelope</CardTitle>
                  <CardDescription>
                    Comparing raw meter readings against safe physics-reconstructed fallback trajectories before running optimization or forecasting studies.
                  </CardDescription>
                </div>
                {telemetryLoading && <Spinner size="sm" />}
              </div>
            </CardHeader>
            <CardContent>
              <EChartsBase
                option={telemetryChartOption}
                height={320}
                loading={telemetryLoading}
              />
            </CardContent>
          </Card>

          {telemetryResult && (
            <Card>
              <CardHeader>
                <CardTitle>Fault Attribution Breakdown</CardTitle>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Fault Channel</TableHead>
                      <TableHead className="text-right">Step Count</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {Object.entries(telemetryResult.fault_counts).map(
                      ([channel, count]) => (
                        <TableRow key={channel}>
                          <TableCell className="font-mono text-xs">{channel}</TableCell>
                          <TableCell className="text-right font-mono text-xs">
                            {count}
                          </TableCell>
                        </TableRow>
                      ),
                    )}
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
