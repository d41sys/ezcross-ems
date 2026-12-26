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
  TransformerWorkbenchIcon,
} from '@/components/ui'
import { showEnvironmentsFailed } from '@/components/layout/environments-failed'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import {
  runDynamicLineRating,
  runPowerQualityHarmonics,
  runSubstationDeferral,
  type ApfControlMode,
  type ConductorPresetName,
  type DynamicLineRatingRequest,
  type DynamicLineRatingResponse,
  type EnvironmentHydrationProvenance,
  type LoadSharingMode,
  type PowerQualityHarmonicsRequest,
  type PowerQualityHarmonicsResponse,
  type SubstationComplianceMode,
  type SubstationDeferralRequest,
  type SubstationDeferralResponse,
} from '@/lib/api/dso-deferral'
import { getEnvironments, type Environment } from '@/lib/api/environments'
import {
  CONDUCTOR_OPTIONS,
  DEFAULT_DLR_PRESET,
  DEFAULT_HARMONICS_PRESET,
  DEFAULT_SUBSTATION_PRESET,
  SampleScenarioBadge,
} from './dso-deferral-presets'

type StudioTab = 'substation' | 'dlr' | 'harmonics'

function fmtNum(value: number | null | undefined, digits = 2): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtEur(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const abs = Math.abs(value)
  if (abs >= 1_000_000) return `€${(value / 1_000_000).toFixed(2)}M`
  if (abs >= 1_000) return `€${(value / 1_000).toFixed(1)}k`
  return `€${value.toFixed(0)}`
}

function parseFinite(raw: string, fallback: number): number {
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : fallback
}

function ProvenanceBanner({
  provenance,
}: {
  provenance: EnvironmentHydrationProvenance | null | undefined
}) {
  if (!provenance) return null
  return (
    <Alert variant="info" size="compact">
      <AlertTitle>
        Environment provenance: {provenance.environment_name} (#{provenance.environment_id},{' '}
        {provenance.country})
      </AlertTitle>
      <AlertDescription>
        LECs: {provenance.lec_count}
        {provenance.total_lec_transformer_mva !== null
          ? ` (${fmtNum(provenance.total_lec_transformer_mva, 2)} MVA)`
          : ''}{' '}
        · Batteries: {provenance.battery_count}
        {provenance.total_battery_power_mw !== null
          ? ` (${fmtNum(provenance.total_battery_power_mw, 2)} MW / ${fmtNum(
              provenance.total_battery_energy_mwh,
              2,
            )} MWh)`
          : ''}{' '}
        · Hydrated fields:{' '}
        {provenance.hydrated_fields.length > 0
          ? provenance.hydrated_fields.join(', ')
          : 'none (explicit form inputs used)'}
      </AlertDescription>
    </Alert>
  )
}

export function DsoDeferralWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('substation')

  // Owned DB environments for optional hydration
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [hydrateFromDb, setHydrateFromDb] = useState<boolean>(false)

  // ── Tab 1: Substation CapEx Deferral state ────────────────────────────────
  const [txRatingMva, setTxRatingMva] = useState<number>(25.0)
  const [bessPowerMw, setBessPowerMw] = useState<number>(8.0)
  const [bessEnergyMwh, setBessEnergyMwh] = useState<number>(24.0)
  const [upgradeCapexEur, setUpgradeCapexEur] = useState<number>(6_500_000)
  const [loadGrowthPct, setLoadGrowthPct] = useState<number>(4.0)
  const [horizonYears, setHorizonYears] = useState<number>(15)
  const [complianceMode, setComplianceMode] = useState<SubstationComplianceMode>('n_minus_1')
  const [sharingMode, setSharingMode] = useState<LoadSharingMode>('impedance')
  const [subResult, setSubResult] = useState<SubstationDeferralResponse | null>(null)
  const [subLoading, setSubLoading] = useState<boolean>(false)
  const [subError, setSubError] = useState<string | null>(null)

  // ── Tab 2: Dynamic Line Rating state ──────────────────────────────────────
  const [conductor, setConductor] = useState<ConductorPresetName>('drake_795_acsr')
  const [voltageKv, setVoltageKv] = useState<number>(110.0)
  const [tMaxC, setTMaxC] = useState<number>(100.0)
  const [windDerate, setWindDerate] = useState<number>(0.85)
  const [confidenceFactor, setConfidenceFactor] = useState<number>(0.95)
  const [terminalLimitA, setTerminalLimitA] = useState<string>('')
  const [dlrPrice, setDlrPrice] = useState<number>(72.0)
  const [dlrCo2, setDlrCo2] = useState<number>(260.0)
  const [dlrResult, setDlrResult] = useState<DynamicLineRatingResponse | null>(null)
  const [dlrLoading, setDlrLoading] = useState<boolean>(false)
  const [dlrError, setDlrError] = useState<string | null>(null)

  // ── Tab 3: IEEE 519 Harmonics & APF state ─────────────────────────────────
  const [vLlKv, setVLlKv] = useState<number>(10.0)
  const [sScMva, setSScMva] = useState<number>(80.0)
  const [pqTxKva, setPqTxKva] = useState<number>(1250.0)
  const [capStepKvar, setCapStepKvar] = useState<number>(100.0)
  const [capNumSteps, setCapNumSteps] = useState<number>(4)
  const [statcomMaxKvar, setStatcomMaxKvar] = useState<number>(250.0)
  const [apfMaxCurrentA, setApfMaxCurrentA] = useState<number>(20.0)
  const [apfMode, setApfMode] = useState<ApfControlMode>('proportional')
  const [reactivePenalty, setReactivePenalty] = useState<number>(0.045)
  const [pqResult, setPqResult] = useState<PowerQualityHarmonicsResponse | null>(null)
  const [pqLoading, setPqLoading] = useState<boolean>(false)
  const [pqError, setPqError] = useState<string | null>(null)

  // Track which tabs have executed their initial sample load
  const [initializedTabs, setInitializedTabs] = useState<Record<StudioTab, boolean>>({
    substation: false,
    dlr: false,
    harmonics: false,
  })

  const parsedEnvId = selectedEnvId !== 'none' ? Number(selectedEnvId) : null

  // StrictMode-safe fetch of user's environments
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) setEnvironments(list)
      })
      .catch(() => {
        if (!cancelled) showEnvironmentsFailed()
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const buildSubstationRequest = useCallback((): SubstationDeferralRequest => {
    const useDbCapacities = parsedEnvId !== null && hydrateFromDb
    return {
      ...DEFAULT_SUBSTATION_PRESET,
      environment_id: parsedEnvId,
      transformers: useDbCapacities
        ? null
        : [
            { id: 'T1', rated_mva: txRatingMva, impedance_pu: 0.1, cooling_mode: 'ONAN' },
            { id: 'T2', rated_mva: txRatingMva, impedance_pu: 0.1, cooling_mode: 'ONAN' },
          ],
      bess: useDbCapacities
        ? null
        : {
            ...DEFAULT_SUBSTATION_PRESET.bess!,
            max_power_mw: bessPowerMw,
            energy_capacity_mwh: bessEnergyMwh,
          },
      economics: {
        ...DEFAULT_SUBSTATION_PRESET.economics,
        upgrade_capex_eur: upgradeCapexEur,
        load_growth_cagr: loadGrowthPct / 100,
        planning_horizon_years: horizonYears,
      },
      compliance_mode: useDbCapacities ? null : complianceMode,
      sharing_mode: sharingMode,
      include_timeseries: true,
    }
  }, [
    parsedEnvId,
    hydrateFromDb,
    txRatingMva,
    bessPowerMw,
    bessEnergyMwh,
    upgradeCapexEur,
    loadGrowthPct,
    horizonYears,
    complianceMode,
    sharingMode,
  ])

  const buildDlrRequest = useCallback((): DynamicLineRatingRequest => {
    const parsedTerminal = terminalLimitA.trim() ? Number(terminalLimitA) : null
    return {
      ...DEFAULT_DLR_PRESET,
      environment_id: parsedEnvId,
      conductor,
      voltage_kv: voltageKv,
      t_max_c: tMaxC,
      wind_speed_derate_factor: windDerate,
      rating_confidence_factor: confidenceFactor,
      i_terminal_limit_a:
        parsedTerminal !== null && Number.isFinite(parsedTerminal) && parsedTerminal > 0
          ? parsedTerminal
          : null,
      electricity_price_eur_per_mwh: dlrPrice,
      co2_intensity_kg_per_mwh: dlrCo2,
      include_timeseries: true,
    }
  }, [
    parsedEnvId,
    conductor,
    voltageKv,
    tMaxC,
    windDerate,
    confidenceFactor,
    terminalLimitA,
    dlrPrice,
    dlrCo2,
  ])

  const buildHarmonicsRequest = useCallback((): PowerQualityHarmonicsRequest => {
    const useDbTx = parsedEnvId !== null && hydrateFromDb
    return {
      ...DEFAULT_HARMONICS_PRESET,
      environment_id: parsedEnvId,
      v_ll_kv: vLlKv,
      s_sc_mva: sScMva,
      transformer_rated_kva: useDbTx ? null : pqTxKva,
      cap_step_kvar: capStepKvar,
      cap_num_steps: capNumSteps,
      statcom_max_kvar: statcomMaxKvar,
      apf_max_current_a: apfMaxCurrentA,
      apf_mode: apfMode,
      reactive_penalty_eur_per_kvarh: reactivePenalty,
      include_timeseries: true,
    }
  }, [
    parsedEnvId,
    hydrateFromDb,
    vLlKv,
    sScMva,
    pqTxKva,
    capStepKvar,
    capNumSteps,
    statcomMaxKvar,
    apfMaxCurrentA,
    apfMode,
    reactivePenalty,
  ])

  const executeSubstation = useCallback(async () => {
    if (!token) return
    setSubLoading(true)
    setSubError(null)
    try {
      const res = await runSubstationDeferral(token, buildSubstationRequest())
      setSubResult(res)
    } catch (err) {
      setSubError(err instanceof Error ? err.message : 'Failed to run substation deferral')
    } finally {
      setSubLoading(false)
    }
  }, [token, buildSubstationRequest])

  const executeDlr = useCallback(async () => {
    if (!token) return
    setDlrLoading(true)
    setDlrError(null)
    try {
      const res = await runDynamicLineRating(token, buildDlrRequest())
      setDlrResult(res)
    } catch (err) {
      setDlrError(err instanceof Error ? err.message : 'Failed to run dynamic line rating')
    } finally {
      setDlrLoading(false)
    }
  }, [token, buildDlrRequest])

  const executeHarmonics = useCallback(async () => {
    if (!token) return
    setPqLoading(true)
    setPqError(null)
    try {
      const res = await runPowerQualityHarmonics(token, buildHarmonicsRequest())
      setPqResult(res)
    } catch (err) {
      setPqError(err instanceof Error ? err.message : 'Failed to run harmonics evaluation')
    } finally {
      setPqLoading(false)
    }
  }, [token, buildHarmonicsRequest])

  // StrictMode-safe initial execution per tab
  useEffect(() => {
    if (!token || initializedTabs[activeTab]) return
    let cancelled = false

    const runInitial = async () => {
      if (activeTab === 'substation') {
        setSubLoading(true)
        setSubError(null)
        try {
          const res = await runSubstationDeferral(token, DEFAULT_SUBSTATION_PRESET)
          if (!cancelled) {
            setSubResult(res)
            setInitializedTabs((prev) => ({ ...prev, substation: true }))
          }
        } catch (err) {
          if (!cancelled) {
            setSubError(err instanceof Error ? err.message : 'Failed to run substation deferral')
          }
        } finally {
          if (!cancelled) setSubLoading(false)
        }
      } else if (activeTab === 'dlr') {
        setDlrLoading(true)
        setDlrError(null)
        try {
          const res = await runDynamicLineRating(token, DEFAULT_DLR_PRESET)
          if (!cancelled) {
            setDlrResult(res)
            setInitializedTabs((prev) => ({ ...prev, dlr: true }))
          }
        } catch (err) {
          if (!cancelled) {
            setDlrError(err instanceof Error ? err.message : 'Failed to run dynamic line rating')
          }
        } finally {
          if (!cancelled) setDlrLoading(false)
        }
      } else {
        setPqLoading(true)
        setPqError(null)
        try {
          const res = await runPowerQualityHarmonics(token, DEFAULT_HARMONICS_PRESET)
          if (!cancelled) {
            setPqResult(res)
            setInitializedTabs((prev) => ({ ...prev, harmonics: true }))
          }
        } catch (err) {
          if (!cancelled) {
            setPqError(err instanceof Error ? err.message : 'Failed to run harmonics evaluation')
          }
        } finally {
          if (!cancelled) setPqLoading(false)
        }
      }
    }

    void runInitial()
    return () => {
      cancelled = true
    }
  }, [token, activeTab, initializedTabs])

  // ── ECharts Option 1A: Multi-year Substation Load Growth & Hot-Spot ───────
  const substationProjectionOption = useMemo<EChartsOption>(() => {
    const rows = subResult?.yearly_projection ?? []
    const years = rows.map((r) => `Yr ${r.year}`)
    const baseMva = rows.map((r) => Number(r.peak_load_mva_baseline.toFixed(2)))
    const bessMva = rows.map((r) =>
      r.peak_load_mva_with_bess !== null ? Number(r.peak_load_mva_with_bess.toFixed(2)) : null,
    )
    const baseHs = rows.map((r) => Number(r.baseline_compliance_peak_hot_spot_c.toFixed(1)))
    const bessHs = rows.map((r) =>
      r.with_bess_compliance_peak_hot_spot_c !== null
        ? Number(r.with_bess_compliance_peak_hot_spot_c.toFixed(1))
        : null,
    )

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 24, right: 56, bottom: 48, left: 56 },
      xAxis: { type: 'category', data: years },
      yAxis: [
        { type: 'value', name: 'Peak Load (MVA)' },
        { type: 'value', name: 'Hot-Spot (°C)', position: 'right' },
      ],
      series: [
        {
          name: 'Baseline Peak (MVA)',
          type: 'bar',
          data: baseMva,
          itemStyle: { color: withAlpha(chartTheme.status.blue, 0.72) },
        },
        {
          name: 'With BESS Peak (MVA)',
          type: 'bar',
          data: bessMva,
          itemStyle: { color: chartTheme.accent },
        },
        {
          name: 'Baseline N-1 Hot-Spot (°C)',
          type: 'line',
          yAxisIndex: 1,
          data: baseHs,
          smooth: true,
          lineStyle: { color: chartTheme.danger, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.danger },
        },
        {
          name: 'With BESS N-1 Hot-Spot (°C)',
          type: 'line',
          yAxisIndex: 1,
          data: bessHs,
          smooth: true,
          lineStyle: { color: chartTheme.status.cyan, width: 2.5 },
          itemStyle: { color: chartTheme.status.cyan },
        },
      ],
    }
  }, [subResult, chartTheme])

  // ── ECharts Option 1B: Year-0 24h Substation BESS Peak Shaving ────────────
  const substationDispatchOption = useMemo<EChartsOption>(() => {
    const ts = subResult?.year_0_bess_timeseries
    const baseLoad = DEFAULT_SUBSTATION_PRESET.load_mw
    const hours = baseLoad.map((_, idx) => `${String(idx).padStart(2, '0')}:00`)
    const netGrid = ts?.net_grid_mw.map((v) => Number(v.toFixed(2))) ?? []
    const socMwh = ts?.soc_mwh.map((v) => Number(v.toFixed(2))) ?? []

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 24, right: 56, bottom: 48, left: 56 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'Power (MW)' },
        { type: 'value', name: 'BESS SoC (MWh)', position: 'right' },
      ],
      series: [
        {
          name: 'Baseline Substation Load (MW)',
          type: 'line',
          data: baseLoad,
          smooth: true,
          lineStyle: { color: chartTheme.status.orange, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.status.orange },
        },
        {
          name: 'Net Load With BESS (MW)',
          type: 'line',
          data: netGrid,
          smooth: true,
          areaStyle: { color: withAlpha(chartTheme.accent, 0.16) },
          lineStyle: { color: chartTheme.accent, width: 2.5 },
          itemStyle: { color: chartTheme.accent },
        },
        {
          name: 'BESS SoC (MWh)',
          type: 'line',
          yAxisIndex: 1,
          data: socMwh,
          smooth: true,
          lineStyle: { color: chartTheme.status.blue, width: 2 },
          itemStyle: { color: chartTheme.status.blue },
        },
      ],
    }
  }, [subResult, chartTheme])

  // ── ECharts Option 2: IEEE 738 DLR vs SLR Ampacity & Export Envelope ──────
  const dlrEnvelopeOption = useMemo<EChartsOption>(() => {
    const ts = dlrResult?.timeseries
    const n = dlrResult?.n_steps ?? 0
    const labels = Array.from({ length: n }, (_, i) => `${String(i).padStart(2, '0')}:00`)
    const pSlr = dlrResult ? Array.from({ length: n }, () => Number(dlrResult.p_slr_mw.toFixed(1))) : []
    const pDlr = ts?.p_dlr_mw.map((v) => Number(v.toFixed(1))) ?? []
    const gen = DEFAULT_DLR_PRESET.generation_mw.slice(0, n)
    const curtSlr = ts?.curtailed_slr_mw.map((v) => Number(v.toFixed(1))) ?? []

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 24, right: 32, bottom: 48, left: 56 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'Corridor Power (MW)' },
      series: [
        {
          name: 'Dynamic Line Rating (DLR MW)',
          type: 'line',
          data: pDlr,
          smooth: true,
          areaStyle: { color: withAlpha(chartTheme.accent, 0.14) },
          lineStyle: { color: chartTheme.accent, width: 2.5 },
          itemStyle: { color: chartTheme.accent },
        },
        {
          name: 'Static Line Rating (SLR MW)',
          type: 'line',
          data: pSlr,
          lineStyle: { color: chartTheme.danger, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.danger },
          symbol: 'none',
        },
        {
          name: 'Available Generation (MW)',
          type: 'line',
          data: gen,
          smooth: true,
          lineStyle: { color: chartTheme.status.blue, width: 2 },
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          name: 'SLR Curtailment (MW)',
          type: 'bar',
          data: curtSlr,
          itemStyle: { color: withAlpha(chartTheme.warning, 0.55) },
        },
      ],
    }
  }, [dlrResult, chartTheme])

  // ── ECharts Option 3: IEEE 519 Harmonics TDD & Apparent Power ─────────────
  const harmonicsChartOption = useMemo<EChartsOption>(() => {
    const ts = pqResult?.timeseries
    const n = pqResult?.network.n_steps ?? 0
    const labels = Array.from({ length: n }, (_, i) => `${String(i).padStart(2, '0')}:00`)
    const baseTdd = ts?.baseline.tdd_pct.map((v) => Number(v.toFixed(2))) ?? []
    const compTdd = ts?.compensated.tdd_pct.map((v) => Number(v.toFixed(2))) ?? []
    const tddLim = pqResult
      ? Array.from({ length: n }, () => Number(pqResult.limits.current.tdd_limit_pct.toFixed(2)))
      : []
    const baseS = ts?.baseline.s_total_kva.map((v) => Number(v.toFixed(1))) ?? []
    const compS = ts?.compensated.s_total_kva.map((v) => Number(v.toFixed(1))) ?? []

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.softColor } },
      grid: { top: 24, right: 56, bottom: 48, left: 56 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'Current TDD (%)' },
        { type: 'value', name: 'Apparent Power (kVA)', position: 'right' },
      ],
      series: [
        {
          name: 'Baseline TDD (%)',
          type: 'line',
          data: baseTdd,
          smooth: true,
          lineStyle: { color: chartTheme.danger, width: 2 },
          itemStyle: { color: chartTheme.danger },
        },
        {
          name: 'Compensated TDD (%)',
          type: 'line',
          data: compTdd,
          smooth: true,
          lineStyle: { color: chartTheme.accent, width: 2.5 },
          itemStyle: { color: chartTheme.accent },
        },
        {
          name: 'IEEE 519 TDD Limit (%)',
          type: 'line',
          data: tddLim,
          symbol: 'none',
          lineStyle: { color: chartTheme.warning, width: 1.5, type: 'dashed' },
          itemStyle: { color: chartTheme.warning },
        },
        {
          name: 'Baseline S_total (kVA)',
          type: 'bar',
          yAxisIndex: 1,
          data: baseS,
          itemStyle: { color: withAlpha(chartTheme.status.blue, 0.35) },
        },
        {
          name: 'Compensated S_total (kVA)',
          type: 'bar',
          yAxisIndex: 1,
          data: compS,
          itemStyle: { color: withAlpha(chartTheme.status.cyan, 0.55) },
        },
      ],
    }
  }, [pqResult, chartTheme])

  return (
    <DashboardPageShell>
      <PageHeader
        eyebrow="DSO Grid Planning & Congestion Studio"
        title="DSO Deferral, Dynamic Line Rating & Harmonics"
        description="Evaluate IEC 60076-7 N-1 substation CapEx deferral with BESS peak shaving, IEEE Std 738 overhead corridor ampacity uplift versus Static Line Rating, and IEEE 519-2022 harmonic + reactive compensation."
        icon={<TransformerWorkbenchIcon className="size-5" aria-hidden="true" />}
        badge={<SampleScenarioBadge />}
      />

      {/* Optional DB Environment Hydration Toolbar */}
      <Card>
        <CardContent className="flex flex-wrap items-end justify-between gap-4 p-4">
          <div className="flex flex-wrap items-end gap-4">
            <Field className="w-72">
              <FieldLabel htmlFor="dso-env-select">Optional Environment (DB Hydration)</FieldLabel>
              <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                <SelectTrigger id="dso-env-select">
                  <SelectValue placeholder="Standalone sample scenario" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Standalone (no DB environment)</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      #{env.id} · {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>

            <div className="flex items-center gap-2.5 pb-2">
              <Switch
                id="dso-hydrate-toggle"
                checked={hydrateFromDb}
                onCheckedChange={setHydrateFromDb}
                disabled={parsedEnvId === null}
              />
              <FieldLabel htmlFor="dso-hydrate-toggle" className="cursor-pointer">
                Hydrate LEC transformer MVA &amp; BESS MW/MWh from DB
              </FieldLabel>
            </div>
          </div>

          <Text variant="caption" tone="muted">
            DB kW / kWh capacities are converted automatically (÷ 1,000) to MVA / MW / MWh.
          </Text>
        </CardContent>
      </Card>

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as StudioTab)}>
        <TabsList>
          <TabsTrigger value="substation">Substation CapEx Deferral (IEC 60076-7)</TabsTrigger>
          <TabsTrigger value="dlr">Dynamic Line Rating (IEEE 738 DLR)</TabsTrigger>
          <TabsTrigger value="harmonics">IEEE 519 Harmonics &amp; APF</TabsTrigger>
        </TabsList>

        {/* ── TAB 1: Substation CapEx Deferral ────────────────────────────── */}
        <TabsContent value="substation" className="mt-4 flex flex-col gap-5">
          <ProvenanceBanner provenance={subResult?.hydrated_from_environment} />

          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>2×25 MVA Congested MV/HV Substation Configuration</CardTitle>
                  <CardDescription>
                    IEC 60076-7 thermal hot-spot aging, N-1 emergency contingency, and slope-trick BESS dispatch.
                  </CardDescription>
                </div>
                <SampleScenarioBadge />
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="tx-mva">Transformer Rating Each (MVA)</FieldLabel>
                <Input
                  id="tx-mva"
                  type="number"
                  step="1"
                  min="1"
                  value={txRatingMva}
                  disabled={parsedEnvId !== null && hydrateFromDb}
                  onChange={(e) => setTxRatingMva(parseFinite(e.target.value, 25))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="bess-mw">BESS Power Rating (MW)</FieldLabel>
                <Input
                  id="bess-mw"
                  type="number"
                  step="0.5"
                  min="0"
                  value={bessPowerMw}
                  disabled={parsedEnvId !== null && hydrateFromDb}
                  onChange={(e) => setBessPowerMw(parseFinite(e.target.value, 8))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="bess-mwh">BESS Energy Capacity (MWh)</FieldLabel>
                <Input
                  id="bess-mwh"
                  type="number"
                  step="1"
                  min="0"
                  value={bessEnergyMwh}
                  disabled={parsedEnvId !== null && hydrateFromDb}
                  onChange={(e) => setBessEnergyMwh(parseFinite(e.target.value, 24))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="upgrade-capex">Upgrade CapEx (€)</FieldLabel>
                <Input
                  id="upgrade-capex"
                  type="number"
                  step="250000"
                  min="0"
                  value={upgradeCapexEur}
                  onChange={(e) => setUpgradeCapexEur(parseFinite(e.target.value, 6_500_000))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="cagr-pct">Annual Load Growth CAGR (%)</FieldLabel>
                <Input
                  id="cagr-pct"
                  type="number"
                  step="0.5"
                  min="0"
                  max="30"
                  value={loadGrowthPct}
                  onChange={(e) => setLoadGrowthPct(parseFinite(e.target.value, 4.0))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="horizon-yrs">Planning Horizon (years)</FieldLabel>
                <Input
                  id="horizon-yrs"
                  type="number"
                  step="1"
                  min="1"
                  max="30"
                  value={horizonYears}
                  onChange={(e) => setHorizonYears(Math.max(1, Math.min(30, Math.round(parseFinite(e.target.value, 15)))))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="compliance-select">Compliance Criterion</FieldLabel>
                <Select
                  value={complianceMode}
                  onValueChange={(v) => setComplianceMode(v as SubstationComplianceMode)}
                >
                  <SelectTrigger id="compliance-select">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="n_minus_1">N-1 Contingency (Emergency Thermal)</SelectItem>
                    <SelectItem value="n_minus_0">N-0 Normal Operation</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="sharing-select">Parallel Load Sharing</FieldLabel>
                <Select
                  value={sharingMode}
                  onValueChange={(v) => setSharingMode(v as LoadSharingMode)}
                >
                  <SelectTrigger id="sharing-select">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="impedance">Impedance-based</SelectItem>
                    <SelectItem value="optimal_thermal">Optimal Thermal Equalized</SelectItem>
                    <SelectItem value="optimal_loss">Minimum Loss</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <div className="flex items-end sm:col-span-2 lg:col-span-4">
                <Button onClick={() => void executeSubstation()} disabled={!token || subLoading}>
                  {subLoading ? <Spinner size="sm" /> : null}
                  Run Substation Deferral Analysis
                </Button>
              </div>
            </CardContent>
          </Card>

          {subError ? (
            <Alert variant="danger">
              <AlertTitle>Substation deferral analysis failed</AlertTitle>
              <AlertDescription>{subError}</AlertDescription>
            </Alert>
          ) : null}

          {subResult ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Upgrade Years Deferred"
                      value={subResult.deferral.years_deferred}
                      unit="yrs"
                      sublabel={`Baseline yr ${subResult.deferral.baseline_upgrade_year ?? '—'} → BESS yr ${
                        subResult.deferral.bess_upgrade_year ?? `>${horizonYears}`
                      }`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Net Discounted NPV"
                      value={fmtEur(subResult.npv_economics.net_npv_eur)}
                      sublabel={`BCR: ${
                        subResult.npv_economics.benefit_cost_ratio !== null
                          ? fmtNum(subResult.npv_economics.benefit_cost_ratio, 2)
                          : '—'
                      }×`}
                      tone={subResult.npv_economics.economically_viable ? 'success' : 'warning'}
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Year-0 Peak Shaving"
                      value={fmtNum(subResult.delta.year_0_peak_mw_reduction, 2)}
                      unit="MW"
                      sublabel={`${fmtNum(subResult.baseline.year_0_peak_mw, 1)} → ${fmtNum(
                        subResult.with_bess.year_0_peak_mw,
                        1,
                      )} MW`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Year-0 N-1 Hot-Spot Relief"
                      value={fmtNum(
                        subResult.delta.year_0_n1_peak_hot_spot_reduction_c ??
                          subResult.delta.year_0_n0_peak_hot_spot_reduction_c,
                        1,
                      )}
                      unit="°C"
                      sublabel={`LoL saved: ${fmtNum(subResult.delta.year_0_n0_lol_hours_saved, 2)} h`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
                <ChartCard
                  title="Multi-Year Load Growth vs BESS Peak Shaving & Hot-Spot"
                  description="Baseline vs BESS-assisted annual peak MVA and IEC 60076-7 compliance hot-spot temperature."
                  height={340}
                  loading={subLoading}
                >
                  <EChartsBase option={substationProjectionOption} height={340} />
                </ChartCard>

                <ChartCard
                  title="Year-0 24h Substation Dispatch & BESS SoC"
                  description="Exact slope-trick optimal peak shaving and arbitrage profile across year 0."
                  height={340}
                  loading={subLoading}
                >
                  <EChartsBase option={substationDispatchOption} height={340} />
                </ChartCard>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Discounted NPV Valuation Breakdown</CardTitle>
                  <CardDescription>
                    Present value of CapEx deferral, energy arbitrage, and transformer insulation life extension vs BESS lifecycle cost.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Component</TableHead>
                        <TableHead className="text-right">Present Value (€)</TableHead>
                        <TableHead className="text-right">Category</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      <TableRow>
                        <TableCell>PV Upgrade CapEx Deferral</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtEur(subResult.npv_economics.pv_upgrade_deferral_eur)}
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge variant="success" size="sm">Benefit</Badge>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>PV Energy Arbitrage Savings</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtEur(subResult.npv_economics.pv_arbitrage_savings_eur)}
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge variant="success" size="sm">Benefit</Badge>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>PV Insulation Loss-of-Life Extension</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtEur(subResult.npv_economics.pv_lol_extension_eur)}
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge variant="success" size="sm">Benefit</Badge>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>BESS Capital Cost + PV O&amp;M</TableCell>
                        <TableCell className="text-right font-mono">
                          -{fmtEur(subResult.npv_economics.total_pv_costs_eur)}
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge variant="warning" size="sm">Cost</Badge>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-semibold">Net Project NPV</TableCell>
                        <TableCell className="text-right font-mono font-semibold">
                          {fmtEur(subResult.npv_economics.net_npv_eur)}
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge
                            variant={subResult.npv_economics.economically_viable ? 'brand' : 'danger'}
                            size="sm"
                          >
                            {subResult.npv_economics.economically_viable ? 'Viable' : 'Negative NPV'}
                          </Badge>
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          ) : null}
        </TabsContent>

        {/* ── TAB 2: IEEE 738 Dynamic Line Rating ─────────────────────────── */}
        <TabsContent value="dlr" className="mt-4 flex flex-col gap-5">
          <ProvenanceBanner provenance={dlrResult?.hydrated_from_environment} />

          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>IEEE Std 738 Overhead Corridor Configuration</CardTitle>
                  <CardDescription>
                    Weather-adjusted dynamic thermal ampacity versus worst-case Static Line Rating (SLR) with forecast uncertainty margins.
                  </CardDescription>
                </div>
                <SampleScenarioBadge />
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="dlr-conductor">Conductor Preset</FieldLabel>
                <Select
                  value={conductor}
                  onValueChange={(v) => setConductor(v as ConductorPresetName)}
                >
                  <SelectTrigger id="dlr-conductor">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CONDUCTOR_OPTIONS.map((opt) => (
                      <SelectItem key={opt.value} value={opt.value}>
                        {opt.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="dlr-kv">Nominal Line Voltage (kV)</FieldLabel>
                <Input
                  id="dlr-kv"
                  type="number"
                  step="10"
                  min="1"
                  value={voltageKv}
                  onChange={(e) => setVoltageKv(parseFinite(e.target.value, 110))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="dlr-tmax">Max Conductor Temp (°C)</FieldLabel>
                <Input
                  id="dlr-tmax"
                  type="number"
                  step="5"
                  min="40"
                  max="200"
                  value={tMaxC}
                  onChange={(e) => setTMaxC(parseFinite(e.target.value, 100))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="dlr-wind-derate">Wind Derate Factor (0–1)</FieldLabel>
                <Input
                  id="dlr-wind-derate"
                  type="number"
                  step="0.05"
                  min="0.1"
                  max="1.0"
                  value={windDerate}
                  onChange={(e) => setWindDerate(parseFinite(e.target.value, 0.85))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="dlr-conf">Rating Confidence Factor (0–1)</FieldLabel>
                <Input
                  id="dlr-conf"
                  type="number"
                  step="0.05"
                  min="0.1"
                  max="1.0"
                  value={confidenceFactor}
                  onChange={(e) => setConfidenceFactor(parseFinite(e.target.value, 0.95))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="dlr-term">Terminal Equipment Limit (A, opt.)</FieldLabel>
                <Input
                  id="dlr-term"
                  type="number"
                  placeholder="Unlimited"
                  value={terminalLimitA}
                  onChange={(e) => setTerminalLimitA(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="dlr-price">Redispatch Value (€/MWh)</FieldLabel>
                <Input
                  id="dlr-price"
                  type="number"
                  step="5"
                  min="0"
                  value={dlrPrice}
                  onChange={(e) => setDlrPrice(parseFinite(e.target.value, 72))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="dlr-co2">Displaced CO₂ (kg/MWh)</FieldLabel>
                <Input
                  id="dlr-co2"
                  type="number"
                  step="10"
                  min="0"
                  value={dlrCo2}
                  onChange={(e) => setDlrCo2(parseFinite(e.target.value, 260))}
                />
              </Field>
              <div className="flex items-end sm:col-span-2 lg:col-span-4">
                <Button onClick={() => void executeDlr()} disabled={!token || dlrLoading}>
                  {dlrLoading ? <Spinner size="sm" /> : null}
                  Run Dynamic Line Rating Study
                </Button>
              </div>
            </CardContent>
          </Card>

          {dlrError ? (
            <Alert variant="danger">
              <AlertTitle>Dynamic line rating evaluation failed</AlertTitle>
              <AlertDescription>{dlrError}</AlertDescription>
            </Alert>
          ) : null}

          {dlrResult && dlrResult.safety_warnings.length > 0 ? (
            <Alert variant="warning">
              <AlertTitle>Thermal Safety Advisory ({dlrResult.steps_dlr_below_slr} steps below SLR)</AlertTitle>
              <AlertDescription>{dlrResult.safety_warnings.join(' ')}</AlertDescription>
            </Alert>
          ) : null}

          {dlrResult ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Mean DLR Uplift vs SLR"
                      value={`${fmtNum(dlrResult.dlr_uplift_ratio.mean, 2)}×`}
                      sublabel={`SLR baseline: ${fmtNum(dlrResult.p_slr_mw, 1)} MW (${fmtNum(
                        dlrResult.i_slr_circuit_a,
                        0,
                      )} A)`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Curtailment Avoided"
                      value={fmtNum(dlrResult.curtailment_avoided_mwh, 1)}
                      unit="MWh"
                      sublabel={`${fmtNum(dlrResult.curtailment_avoided_pct, 1)}% of SLR curtailment`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Redispatch Cost Saved"
                      value={fmtEur(dlrResult.redispatch_cost_saved_eur)}
                      sublabel={`Congestion relieved: ${fmtNum(dlrResult.congestion_hours_relieved, 1)} h`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="CO₂ Avoided"
                      value={fmtNum(dlrResult.co2_avoided_tco2, 2)}
                      unit="tCO₂"
                      sublabel={`Energy balance err: ${dlrResult.dlr_conservation_error_mwh.toExponential(1)} MWh`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
              </div>

              <ChartCard
                title="DLR vs SLR Corridor Ampacity & Renewable Export Envelope"
                description="Step-by-step IEEE 738 dynamic capacity compared against worst-case Static Line Rating and corridor generation."
                height={360}
                loading={dlrLoading}
              >
                <EChartsBase option={dlrEnvelopeOption} height={360} />
              </ChartCard>

              <Card>
                <CardHeader>
                  <CardTitle>DLR Uplift Distribution &amp; Energy Balance Audit</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Metric</TableHead>
                        <TableHead className="text-right">SLR Baseline</TableHead>
                        <TableHead className="text-right">Dynamic Line Rating</TableHead>
                        <TableHead className="text-right">Delta / Uplift</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      <TableRow>
                        <TableCell>Corridor Exported Energy (MWh)</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(dlrResult.slr_exported_mwh, 1)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(dlrResult.dlr_exported_mwh, 1)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          +{fmtNum(dlrResult.curtailment_avoided_mwh, 1)} MWh
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Curtailed Renewable Energy (MWh)</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(dlrResult.slr_curtailed_mwh, 1)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(dlrResult.dlr_curtailed_mwh, 1)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          -{fmtNum(dlrResult.curtailment_avoided_pct, 1)}%
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>DLR Uplift Ratio (Min / P10 / P50 / P90 / Max)</TableCell>
                        <TableCell className="text-right font-mono">1.00×</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(dlrResult.dlr_uplift_ratio.min, 2)} /{' '}
                          {fmtNum(dlrResult.dlr_uplift_ratio.p10, 2)} /{' '}
                          {fmtNum(dlrResult.dlr_uplift_ratio.median, 2)} /{' '}
                          {fmtNum(dlrResult.dlr_uplift_ratio.p90, 2)} /{' '}
                          {fmtNum(dlrResult.dlr_uplift_ratio.max, 2)}×
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          Mean {fmtNum(dlrResult.dlr_uplift_ratio.mean, 2)}×
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          ) : null}
        </TabsContent>

        {/* ── TAB 3: IEEE 519 Harmonics & APF Studio ──────────────────────── */}
        <TabsContent value="harmonics" className="mt-4 flex flex-col gap-5">
          <ProvenanceBanner provenance={pqResult?.hydrated_from_environment} />

          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>MV PCC Harmonics, K-Factor &amp; APF/STATCOM Mitigation</CardTitle>
                  <CardDescription>
                    IEEE 519-2022 TDD/THD-V compliance, IEEE C57.110 transformer derating, switched capacitor bank, STATCOM, and Active Power Filter sizing.
                  </CardDescription>
                </div>
                <SampleScenarioBadge />
              </div>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="pq-vll">PCC Voltage V_LL (kV)</FieldLabel>
                <Input
                  id="pq-vll"
                  type="number"
                  step="0.5"
                  min="0.4"
                  value={vLlKv}
                  onChange={(e) => setVLlKv(parseFinite(e.target.value, 10))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-ssc">Short-Circuit Power S_sc (MVA)</FieldLabel>
                <Input
                  id="pq-ssc"
                  type="number"
                  step="5"
                  min="1"
                  value={sScMva}
                  onChange={(e) => setSScMva(parseFinite(e.target.value, 80))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-tx-kva">Transformer Rating (kVA)</FieldLabel>
                <Input
                  id="pq-tx-kva"
                  type="number"
                  step="50"
                  min="50"
                  value={pqTxKva}
                  disabled={parsedEnvId !== null && hydrateFromDb}
                  onChange={(e) => setPqTxKva(parseFinite(e.target.value, 1250))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-pen">Reactive Penalty (€/kvarh)</FieldLabel>
                <Input
                  id="pq-pen"
                  type="number"
                  step="0.005"
                  min="0"
                  value={reactivePenalty}
                  onChange={(e) => setReactivePenalty(parseFinite(e.target.value, 0.045))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-cap-step">Capacitor Step Size (kvar)</FieldLabel>
                <Input
                  id="pq-cap-step"
                  type="number"
                  step="25"
                  min="0"
                  value={capStepKvar}
                  onChange={(e) => setCapStepKvar(parseFinite(e.target.value, 100))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-cap-num">Capacitor Bank Steps</FieldLabel>
                <Input
                  id="pq-cap-num"
                  type="number"
                  step="1"
                  min="0"
                  max="50"
                  value={capNumSteps}
                  onChange={(e) => setCapNumSteps(Math.max(0, Math.round(parseFinite(e.target.value, 4))))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-statcom">STATCOM Rating (kvar)</FieldLabel>
                <Input
                  id="pq-statcom"
                  type="number"
                  step="25"
                  min="0"
                  value={statcomMaxKvar}
                  onChange={(e) => setStatcomMaxKvar(parseFinite(e.target.value, 250))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-apf">APF Max Current (A RMS)</FieldLabel>
                <Input
                  id="pq-apf"
                  type="number"
                  step="2"
                  min="0"
                  value={apfMaxCurrentA}
                  onChange={(e) => setApfMaxCurrentA(parseFinite(e.target.value, 20))}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="pq-apf-mode">APF Dispatch Priority</FieldLabel>
                <Select value={apfMode} onValueChange={(v) => setApfMode(v as ApfControlMode)}>
                  <SelectTrigger id="pq-apf-mode">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="proportional">Proportional Cancellation</SelectItem>
                    <SelectItem value="k_factor_priority">K-Factor Priority (High Orders First)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <div className="flex items-end sm:col-span-1 lg:col-span-3">
                <Button onClick={() => void executeHarmonics()} disabled={!token || pqLoading}>
                  {pqLoading ? <Spinner size="sm" /> : null}
                  Run IEEE 519 &amp; APF Study
                </Button>
              </div>
            </CardContent>
          </Card>

          {pqError ? (
            <Alert variant="danger">
              <AlertTitle>Power quality harmonics analysis failed</AlertTitle>
              <AlertDescription>{pqError}</AlertDescription>
            </Alert>
          ) : null}

          {pqResult ? (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Total Cost Savings"
                      value={fmtEur(pqResult.delta.total_cost_savings_eur)}
                      sublabel={`Reactive penalty saved: ${fmtEur(
                        pqResult.delta.reactive_penalty_savings_eur,
                      )}`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Peak TDD Reduction"
                      value={fmtNum(pqResult.delta.peak_tdd_reduction_pct, 2)}
                      unit="%-pts"
                      sublabel={`${fmtNum(pqResult.baseline.power_quality.peak_tdd_pct, 2)}% → ${fmtNum(
                        pqResult.compensated.power_quality.peak_tdd_pct,
                        2,
                      )}%`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Peak THD-V Reduction"
                      value={fmtNum(pqResult.delta.peak_thd_v_reduction_pct, 2)}
                      unit="%-pts"
                      sublabel={`Limit: ${fmtNum(pqResult.limits.voltage.thd_v_limit_pct, 1)}%`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="p-4">
                    <CardStat
                      label="Peak K-Factor Reduction"
                      value={fmtNum(pqResult.delta.peak_k_factor_reduction, 2)}
                      sublabel={`Violations avoided: ${pqResult.delta.ieee519_violation_steps_avoided} steps`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
              </div>

              <ChartCard
                title="Baseline vs Compensated Harmonics (TDD %) & Apparent Power (kVA)"
                description="Effect of switched capacitor bank, STATCOM, and Active Power Filter on current distortion and PCC loading."
                height={360}
                loading={pqLoading}
              >
                <EChartsBase option={harmonicsChartOption} height={360} />
              </ChartCard>

              <Card>
                <CardHeader>
                  <CardTitle>Baseline vs Compensated Compliance &amp; Cost Comparison</CardTitle>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Indicator</TableHead>
                        <TableHead className="text-right">Baseline</TableHead>
                        <TableHead className="text-right">Compensated</TableHead>
                        <TableHead className="text-right">Delta</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      <TableRow>
                        <TableCell>IEEE 519 P95 Compliance</TableCell>
                        <TableCell className="text-right">
                          <Badge
                            variant={pqResult.baseline.compliance.ieee519_p95_compliant ? 'success' : 'danger'}
                            size="sm"
                          >
                            {pqResult.baseline.compliance.ieee519_p95_compliant ? 'Compliant' : 'Violation'}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right">
                          <Badge
                            variant={pqResult.compensated.compliance.ieee519_p95_compliant ? 'success' : 'danger'}
                            size="sm"
                          >
                            {pqResult.compensated.compliance.ieee519_p95_compliant ? 'Compliant' : 'Violation'}
                          </Badge>
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {pqResult.delta.ieee519_violation_steps_avoided} steps rescued
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Peak Current TDD (%)</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.baseline.power_quality.peak_tdd_pct, 2)}%
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.compensated.power_quality.peak_tdd_pct, 2)}%
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          -{fmtNum(pqResult.delta.peak_tdd_reduction_pct, 2)}%-pts
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Peak Voltage THD-V (%)</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.baseline.power_quality.peak_thd_v_pct, 2)}%
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.compensated.power_quality.peak_thd_v_pct, 2)}%
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          -{fmtNum(pqResult.delta.peak_thd_v_reduction_pct, 2)}%-pts
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Transformer Peak K-Factor</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.baseline.transformer.peak_k_factor, 2)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.compensated.transformer.peak_k_factor, 2)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          -{fmtNum(pqResult.delta.peak_k_factor_reduction, 2)}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell>Peak Apparent Power (kVA)</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.baseline.power_quality.peak_s_total_kva, 1)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtNum(pqResult.compensated.power_quality.peak_s_total_kva, 1)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          -{fmtNum(pqResult.delta.peak_s_total_reduction_kva, 1)} kVA
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-semibold">Total Power Quality Cost (€)</TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtEur(pqResult.baseline.costs.total_cost_eur)}
                        </TableCell>
                        <TableCell className="text-right font-mono">
                          {fmtEur(pqResult.compensated.costs.total_cost_eur)}
                        </TableCell>
                        <TableCell className="text-right font-mono font-semibold">
                          -{fmtEur(pqResult.delta.total_cost_savings_eur)}
                        </TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          ) : null}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
