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
  EmptyState,
  Field,
  FieldLabel,
  Input,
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
import { useChartTheme } from '@/hooks/use-chart-theme'
import {
  analyzeBessThermal,
  analyzePvIec61724,
  analyzeSecondLifeRacks,
  getEnvironments,
  validateEnvironmentSite,
  type BessChemistry,
  type BessThermalPreset,
  type BessThermalResponse,
  type BessTmsArchitecture,
  type Environment,
  type PvDiagnosticPreset,
  type PvIec61724Response,
  type SecondLifePreset,
  type SecondLifeRacksResponse,
  type SiteValidationResponse,
} from '@/lib/api'

type DiagnosticTab = 'second-life' | 'bess-thermal' | 'pv-iec61724' | 'site-validation'

function fmt(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtError(err: unknown): string {
  return err instanceof Error ? err.message : 'Request failed'
}

function diagnosisBadgeVariant(
  diagnosis: PvIec61724Response['diagnostics']['primary_diagnosis'],
): 'success' | 'warning' | 'danger' {
  if (diagnosis === 'normal') return 'success'
  if (diagnosis === 'string_outage') return 'danger'
  return 'warning'
}

function diagnosisLabel(
  diagnosis: PvIec61724Response['diagnostics']['primary_diagnosis'],
): string {
  switch (diagnosis) {
    case 'normal':
      return 'Healthy operation'
    case 'soiling_drift':
      return 'Soiling drift detected'
    case 'inverter_clipping':
      return 'Inverter clipping detected'
    case 'string_outage':
      return 'String outage detected'
  }
}

export function AssetDiagnosticsWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<DiagnosticTab>('second-life')

  // Real DB environments for optional hydration & site commissioning validation
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [envsLoaded, setEnvsLoaded] = useState(false)
  const [envsError, setEnvsError] = useState<string | null>(null)
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')

  // Tab 1: Second-Life BESS Racks
  const [slPreset, setSlPreset] = useState<SecondLifePreset>('bengtsfors_3500kwh')
  const [slModulesPerString, setSlModulesPerString] = useState<string>('4')
  const [slMinSoh, setSlMinSoh] = useState<string>('0.60')
  const [slResult, setSlResult] = useState<SecondLifeRacksResponse | null>(null)
  const [slLoading, setSlLoading] = useState(false)
  const [slError, setSlError] = useState<string | null>(null)

  // Tab 2: Electro-Thermal Setpoints
  const [thPreset, setThPreset] = useState<BessThermalPreset>('summer_peak_lfp')
  const [thChemistry, setThChemistry] = useState<BessChemistry>('lfp')
  const [thArchitecture, setThArchitecture] = useState<BessTmsArchitecture>('liquid_cooled')
  const [thBaselineCoolSp, setThBaselineCoolSp] = useState<string>('28')
  const [thResult, setThResult] = useState<BessThermalResponse | null>(null)
  const [thLoading, setThLoading] = useState(false)
  const [thError, setThError] = useState<string | null>(null)

  // Tab 3: PV IEC 61724 Diagnostics
  const [pvPreset, setPvPreset] = useState<PvDiagnosticPreset>('healthy_clear_sky')
  const [pvP0Override, setPvP0Override] = useState<string>('')
  const [pvInverterOverride, setPvInverterOverride] = useState<string>('')
  const [pvResult, setPvResult] = useState<PvIec61724Response | null>(null)
  const [pvLoading, setPvLoading] = useState(false)
  const [pvError, setPvError] = useState<string | null>(null)

  // Tab 4: Site Commissioning Validation
  const [siteResult, setSiteResult] = useState<SiteValidationResponse | null>(null)
  const [siteLoading, setSiteLoading] = useState(false)
  const [siteError, setSiteError] = useState<string | null>(null)

  const parsedEnvId = selectedEnvId !== 'none' ? Number(selectedEnvId) : null

  // Load owned environments from DB (StrictMode-safe)
  useEffect(() => {
    if (!token || envsLoaded || envsError !== null) return
    let cancelled = false

    getEnvironments(token)
      .then((rows) => {
        if (cancelled) return
        setEnvironments(rows)
        setEnvsLoaded(true)
      })
      .catch((err) => {
        if (cancelled) return
        setEnvsError(fmtError(err))
      })

    return () => {
      cancelled = true
    }
  }, [token, envsLoaded, envsError])

  const runSecondLife = useCallback(async () => {
    if (!token) return
    const mps = Number(slModulesPerString)
    const minSoh = Number(slMinSoh)
    if (!Number.isInteger(mps) || mps < 1 || mps > 50) {
      setSlError('Modules per string must be an integer between 1 and 50.')
      return
    }
    if (!Number.isFinite(minSoh) || minSoh <= 0 || minSoh >= 1) {
      setSlError('Min SOH threshold must be strictly between 0 and 1.')
      return
    }
    setSlLoading(true)
    setSlError(null)
    try {
      const data = await analyzeSecondLifeRacks(token, {
        preset: slPreset,
        environment_id: parsedEnvId,
        modules_per_string: mps,
        min_soh_threshold: minSoh,
      })
      setSlResult(data)
    } catch (err) {
      setSlError(fmtError(err))
    } finally {
      setSlLoading(false)
    }
  }, [token, slPreset, parsedEnvId, slModulesPerString, slMinSoh])

  const runThermal = useCallback(async () => {
    if (!token) return
    const sp = Number(thBaselineCoolSp)
    if (!Number.isFinite(sp) || sp < 5 || sp > 45) {
      setThError('Baseline cooling setpoint must be between 5 and 45 °C.')
      return
    }
    setThLoading(true)
    setThError(null)
    try {
      const data = await analyzeBessThermal(token, {
        preset: thPreset,
        environment_id: parsedEnvId,
        chemistry: thChemistry,
        tms_architecture: thArchitecture,
        baseline_cool_setpoint_c: sp,
        include_setpoint_tradeoff: true,
      })
      setThResult(data)
    } catch (err) {
      setThError(fmtError(err))
    } finally {
      setThLoading(false)
    }
  }, [token, thPreset, parsedEnvId, thChemistry, thArchitecture, thBaselineCoolSp])

  const runPv = useCallback(async () => {
    if (!token) return
    const p0 = pvP0Override.trim() ? Number(pvP0Override) : undefined
    const inv = pvInverterOverride.trim() ? Number(pvInverterOverride) : undefined
    if (p0 !== undefined && (!Number.isFinite(p0) || p0 <= 0)) {
      setPvError('Installed DC rating P0 must be a positive number.')
      return
    }
    if (inv !== undefined && (!Number.isFinite(inv) || inv <= 0)) {
      setPvError('Inverter AC rated power must be a positive number.')
      return
    }
    setPvLoading(true)
    setPvError(null)
    try {
      const data = await analyzePvIec61724(token, {
        preset: pvPreset,
        environment_id: parsedEnvId,
        ...(p0 !== undefined ? { p0_kwp: p0 } : {}),
        ...(inv !== undefined ? { inverter_ac_rated_kw: inv } : {}),
      })
      setPvResult(data)
    } catch (err) {
      setPvError(fmtError(err))
    } finally {
      setPvLoading(false)
    }
  }, [token, pvPreset, parsedEnvId, pvP0Override, pvInverterOverride])

  const runSiteValidation = useCallback(
    async (envId: number) => {
      if (!token) return
      setSiteLoading(true)
      setSiteError(null)
      try {
        const data = await validateEnvironmentSite(token, envId)
        setSiteResult(data)
      } catch (err) {
        setSiteError(fmtError(err))
      } finally {
        setSiteLoading(false)
      }
    },
    [token],
  )

  // StrictMode-safe initial auto-load per tab (guarded on committed React state, zero ref locks)
  useEffect(() => {
    if (!token || activeTab !== 'second-life' || slResult !== null || slError !== null) return
    let cancelled = false
    analyzeSecondLifeRacks(token, {
      preset: slPreset,
      environment_id: parsedEnvId,
      modules_per_string: Number(slModulesPerString) || 4,
      min_soh_threshold: Number(slMinSoh) || 0.6,
    })
      .then((data) => {
        if (!cancelled) setSlResult(data)
      })
      .catch((err) => {
        if (!cancelled) setSlError(fmtError(err))
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, slResult, slError, slPreset, parsedEnvId, slModulesPerString, slMinSoh])

  useEffect(() => {
    if (!token || activeTab !== 'bess-thermal' || thResult !== null || thError !== null) return
    let cancelled = false
    analyzeBessThermal(token, {
      preset: thPreset,
      environment_id: parsedEnvId,
      chemistry: thChemistry,
      tms_architecture: thArchitecture,
      baseline_cool_setpoint_c: Number(thBaselineCoolSp) || 28,
      include_setpoint_tradeoff: true,
    })
      .then((data) => {
        if (!cancelled) setThResult(data)
      })
      .catch((err) => {
        if (!cancelled) setThError(fmtError(err))
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, thResult, thError, thPreset, parsedEnvId, thChemistry, thArchitecture, thBaselineCoolSp])

  useEffect(() => {
    if (!token || activeTab !== 'pv-iec61724' || pvResult !== null || pvError !== null) return
    let cancelled = false
    analyzePvIec61724(token, {
      preset: pvPreset,
      environment_id: parsedEnvId,
    })
      .then((data) => {
        if (!cancelled) setPvResult(data)
      })
      .catch((err) => {
        if (!cancelled) setPvError(fmtError(err))
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, pvResult, pvError, pvPreset, parsedEnvId])

  useEffect(() => {
    if (!token || activeTab !== 'site-validation' || siteResult !== null || siteError !== null) {
      return
    }
    const targetId = parsedEnvId ?? (environments.length > 0 ? environments[0].id : null)
    if (targetId === null) return
    let cancelled = false
    validateEnvironmentSite(token, targetId)
      .then((data) => {
        if (!cancelled) setSiteResult(data)
      })
      .catch((err) => {
        if (!cancelled) setSiteError(fmtError(err))
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, siteResult, siteError, parsedEnvId, environments])

  const slBusy = slLoading || (Boolean(token) && activeTab === 'second-life' && slResult === null && slError === null)
  const thBusy = thLoading || (Boolean(token) && activeTab === 'bess-thermal' && thResult === null && thError === null)
  const pvBusy = pvLoading || (Boolean(token) && activeTab === 'pv-iec61724' && pvResult === null && pvError === null)
  const siteTargetId = parsedEnvId ?? (environments.length > 0 ? environments[0].id : null)
  const siteBusy =
    siteLoading ||
    (Boolean(token) && activeTab === 'site-validation' && siteTargetId !== null && siteResult === null && siteError === null)

  // ── ECharts Options ────────────────────────────────────────────────────────

  const secondLifeComparisonOption = useMemo<EChartsOption>(() => {
    if (!slResult) return {}
    const { binning } = slResult
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0 },
      grid: { top: 20, right: 20, bottom: 42, left: 60 },
      xAxis: {
        type: 'category',
        data: ['Unsorted assembly', 'Matched binning'],
      },
      yAxis: {
        type: 'value',
        name: 'kWh',
      },
      series: [
        {
          name: 'Usable capacity (kWh)',
          type: 'bar',
          barMaxWidth: 44,
          itemStyle: { color: chartTheme.success, borderRadius: [4, 4, 0, 0] },
          data: [
            Number(binning.unsorted_usable_capacity_kwh.toFixed(1)),
            Number(binning.binned_usable_capacity_kwh.toFixed(1)),
          ],
        },
        {
          name: 'Stranded mismatch (kWh)',
          type: 'bar',
          barMaxWidth: 44,
          itemStyle: { color: chartTheme.warning, borderRadius: [4, 4, 0, 0] },
          data: [
            Number(binning.unsorted_stranded_capacity_kwh.toFixed(1)),
            Number(binning.binned_stranded_capacity_kwh.toFixed(1)),
          ],
        },
      ],
    }
  }, [slResult, chartTheme])

  const secondLifeDispatchOption = useMemo<EChartsOption>(() => {
    if (!slResult) return {}
    const sched = slResult.dispatch.schedule
    const labels = sched.soc_fraction.map((_, idx) => `H${idx + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { top: 20, right: 56, bottom: 42, left: 56 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'kW' },
        { type: 'value', name: 'SoC %', min: 0, max: 100 },
      ],
      series: [
        {
          name: 'Discharge (kW)',
          type: 'bar',
          stack: 'power',
          itemStyle: { color: chartTheme.node.bess },
          data: sched.discharge_kw.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Charge (kW)',
          type: 'bar',
          stack: 'power',
          itemStyle: { color: chartTheme.status.blue },
          data: sched.charge_kw.map((v) => Number((-v).toFixed(1))),
        },
        {
          name: 'Pack SoC (%)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2, color: chartTheme.accent },
          itemStyle: { color: chartTheme.accent },
          data: sched.soc_fraction.map((v) => Number((v * 100).toFixed(1))),
        },
      ],
    }
  }, [slResult, chartTheme])

  const thermalTrajectoryOption = useMemo<EChartsOption>(() => {
    if (!thResult) return {}
    const baseT = thResult.baseline.t_cell_c ?? []
    const optT = thResult.optimized.t_cell_c ?? []
    const optAux = thResult.optimized.p_aux_kw ?? []
    const labels = thResult.t_ambient_c.map((_, idx) => `H${idx + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { top: 20, right: 56, bottom: 42, left: 52 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: '°C' },
        { type: 'value', name: 'TMS Aux (kW)' },
      ],
      series: [
        {
          name: 'Ambient (°C)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 1.5, type: 'dashed', color: chartTheme.axisColor },
          itemStyle: { color: chartTheme.axisColor },
          data: thResult.t_ambient_c.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Fixed-setpoint cell (°C)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2, color: chartTheme.warning },
          itemStyle: { color: chartTheme.warning },
          data: baseT.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Pre-cooling cell (°C)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2.5, color: chartTheme.success },
          itemStyle: { color: chartTheme.success },
          data: optT.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Optimized TMS aux (kW)',
          type: 'bar',
          yAxisIndex: 1,
          itemStyle: { color: chartTheme.status.cyan, opacity: 0.45 },
          data: optAux.map((v) => Number(v.toFixed(2))),
        },
      ],
    }
  }, [thResult, chartTheme])

  const thermalParetoOption = useMemo<EChartsOption>(() => {
    const rows = thResult?.setpoint_tradeoff?.setpoints ?? []
    if (rows.length === 0) return {}
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { top: 20, right: 24, bottom: 42, left: 56 },
      xAxis: {
        type: 'category',
        data: rows.map((r) => `${r.cool_setpoint_c}°C`),
      },
      yAxis: { type: 'value', name: 'EUR' },
      series: [
        {
          name: 'TMS aux cost (EUR)',
          type: 'bar',
          stack: 'cost',
          itemStyle: { color: chartTheme.status.blue },
          data: rows.map((r) => Number(r.tms_aux_cost_eur.toFixed(2))),
        },
        {
          name: 'Arrhenius fade cost (EUR)',
          type: 'bar',
          stack: 'cost',
          itemStyle: { color: chartTheme.warning },
          data: rows.map((r) => Number(r.degradation_cost_eur.toFixed(2))),
        },
        {
          name: 'Total cost (EUR)',
          type: 'line',
          smooth: true,
          lineStyle: { width: 2.5, color: chartTheme.accent },
          itemStyle: { color: chartTheme.accent },
          data: rows.map((r) => Number(r.total_tms_and_deg_cost_eur.toFixed(2))),
        },
      ],
    }
  }, [thResult, chartTheme])

  const pvSeriesOption = useMemo<EChartsOption>(() => {
    if (!pvResult) return {}
    const labels = pvResult.poa_irradiance_w_m2.map((_, idx) => `H${idx + 1}`)
    const unclipped = pvResult.clipping?.unclipped_ac_kw ?? []
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { top: 20, right: 56, bottom: 42, left: 56 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'AC Power (kW)' },
        { type: 'value', name: 'POA (W/m²)' },
      ],
      series: [
        ...(unclipped.length > 0
          ? [
              {
                name: 'Unclipped AC (kW)',
                type: 'line' as const,
                smooth: true,
                showSymbol: false,
                lineStyle: { width: 1.5, type: 'dashed' as const, color: chartTheme.warning },
                itemStyle: { color: chartTheme.warning },
                data: unclipped.map((v) => Number(v.toFixed(1))),
              },
            ]
          : []),
        {
          name: 'Measured AC (kW)',
          type: 'line',
          smooth: true,
          showSymbol: false,
          lineStyle: { width: 2.5, color: chartTheme.node.pv },
          itemStyle: { color: chartTheme.node.pv },
          data: pvResult.measured_ac_power_kw.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'POA irradiance (W/m²)',
          type: 'bar',
          yAxisIndex: 1,
          itemStyle: { color: chartTheme.status.yellow, opacity: 0.25 },
          data: pvResult.poa_irradiance_w_m2.map((v) => Number(v.toFixed(0))),
        },
      ],
    }
  }, [pvResult, chartTheme])

  const pvYieldOption = useMemo<EChartsOption>(() => {
    if (!pvResult) return {}
    const { iec61724 } = pvResult
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { top: 20, right: 20, bottom: 32, left: 56 },
      xAxis: {
        type: 'category',
        data: ['Ref Yr', 'Capture Lc', 'Array Ya', 'System Ls', 'Final Yf'],
      },
      yAxis: { type: 'value', name: 'Equivalent hours (h)' },
      series: [
        {
          type: 'bar',
          barMaxWidth: 42,
          data: [
            { value: Number(iec61724.reference_yield_h.toFixed(2)), itemStyle: { color: chartTheme.status.blue } },
            { value: Number(iec61724.capture_loss_h.toFixed(2)), itemStyle: { color: chartTheme.warning } },
            { value: Number(iec61724.array_yield_h.toFixed(2)), itemStyle: { color: chartTheme.status.cyan } },
            { value: Number(iec61724.system_loss_h.toFixed(2)), itemStyle: { color: chartTheme.danger } },
            { value: Number(iec61724.final_yield_h.toFixed(2)), itemStyle: { color: chartTheme.success } },
          ],
          itemStyle: { borderRadius: [4, 4, 0, 0] },
        },
      ],
    }
  }, [pvResult, chartTheme])

  return (
    <DashboardPageShell
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          title="Asset Diagnostics & Commissioning"
          description="Second-life EV BESS rack binning, electro-thermal TMS setpoint optimization, PV IEC 61724-1 fault analysis, and pre-simulation site validation."
          badge={
            parsedEnvId !== null ? (
              <Badge variant="brand">DB Environment #{parsedEnvId}</Badge>
            ) : (
              <Badge variant="neutral">Sample scenario (labelled)</Badge>
            )
          }
        />
      }
    >
      {/* Shared DB Environment Hydration Bar */}
      <Card>
        <CardContent className="flex flex-wrap items-end justify-between gap-4 pt-4">
          <div className="flex flex-wrap items-end gap-4">
            <Field className="w-72">
              <FieldLabel>Hydrate from DB Environment</FieldLabel>
              <Select
                value={selectedEnvId}
                onValueChange={(val) => {
                  setSelectedEnvId(val)
                  setSiteResult(null)
                  setSiteError(null)
                }}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Standalone sample scenario" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">None — standalone sample scenario</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <div className="flex flex-col gap-1 pb-1">
              <Text size="xs" tone="muted">
                {parsedEnvId !== null
                  ? 'Capacities hydrate from your saved DB assets while synthetic profiles stay explicitly badged as Sample.'
                  : 'Select an environment to hydrate real BESS/PV capacities or run site commissioning checks.'}
              </Text>
            </div>
          </div>
          {envsError && (
            <Badge variant="warning">Environments list unavailable: {envsError}</Badge>
          )}
        </CardContent>
      </Card>

      <Tabs
        value={activeTab}
        onValueChange={(next) => setActiveTab(next as DiagnosticTab)}
        className="flex flex-col gap-4"
      >
        <TabsList>
          <TabsTrigger value="second-life">Second-Life BESS Racks</TabsTrigger>
          <TabsTrigger value="bess-thermal">Electro-Thermal Setpoints</TabsTrigger>
          <TabsTrigger value="pv-iec61724">PV IEC 61724 Diagnostics</TabsTrigger>
          <TabsTrigger value="site-validation">Site Commissioning Validation</TabsTrigger>
        </TabsList>

        {/* ── Tab 1: Second-Life BESS Racks ────────────────────────────────── */}
        <TabsContent value="second-life" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Second-Life EV Pack Binning & KKT Rack Sharing</CardTitle>
                  <CardDescription>
                    Compares unsorted series strings vs matched binning and equal-split vs exact KKT minimum-loss parallel rack allocation.
                  </CardDescription>
                </div>
                {slResult?.is_sample_data && (
                  <Badge variant="warning">Sample scenario</Badge>
                )}
              </div>
            </CardHeader>
            <CardContent className="flex flex-wrap items-end gap-4">
              <Field className="w-64">
                <FieldLabel>Module Pool Preset (Sample)</FieldLabel>
                <Select
                  value={slPreset}
                  onValueChange={(v) => setSlPreset(v as SecondLifePreset)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="bengtsfors_3500kwh">
                      Bengtsfors Energy Park (~3.5 MWh)
                    </SelectItem>
                    <SelectItem value="mixed_ev_fleet_800kwh">
                      Mixed EV Depot (~800 kWh)
                    </SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field className="w-36">
                <FieldLabel>Modules / string</FieldLabel>
                <Input
                  type="number"
                  min={1}
                  max={50}
                  value={slModulesPerString}
                  onChange={(e) => setSlModulesPerString(e.target.value)}
                />
              </Field>
              <Field className="w-36">
                <FieldLabel>Min SOH floor</FieldLabel>
                <Input
                  type="number"
                  step="0.02"
                  min={0.1}
                  max={0.95}
                  value={slMinSoh}
                  onChange={(e) => setSlMinSoh(e.target.value)}
                />
              </Field>
              <Button onClick={runSecondLife} disabled={slBusy || !token}>
                {slBusy && <Spinner className="mr-2 size-3.5" />}
                Run rack synthesis
              </Button>
            </CardContent>
          </Card>

          {slError && (
            <Alert variant="danger">
              <AlertTitle>Second-life BESS analysis failed</AlertTitle>
              <AlertDescription className="flex items-center justify-between gap-4">
                <span>{slError}</span>
                <Button variant="outline" size="sm" onClick={runSecondLife}>
                  Retry
                </Button>
              </AlertDescription>
            </Alert>
          )}

          {slBusy && !slResult && (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
            </div>
          )}

          {slResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Binned Usable Capacity"
                      value={fmt(slResult.binning.binned_usable_capacity_kwh, 0)}
                      unit="kWh"
                      delta={Number(slResult.binning.capacity_gain_pct.toFixed(1))}
                      sublabel={`+${fmt(slResult.binning.unlocked_capacity_kwh, 0)} kWh vs unsorted`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="KKT Ohmic Loss Savings"
                      value={fmt(slResult.rack_sharing.ohmic_loss_savings_pct, 1)}
                      unit="%"
                      sublabel={`${fmt(slResult.rack_sharing.total_ohmic_loss_savings_kwh, 2)} kWh saved vs equal split`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Second-Life LCOS / RUL"
                      value={fmt(slResult.economics.lcos_eur_per_kwh, 3)}
                      unit="EUR/kWh"
                      sublabel={`RUL ${fmt(slResult.economics.rul_years, 1)} yr · ${slResult.binning.num_strings} racks`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Avoided Embodied CO₂"
                      value={fmt(slResult.economics.net_avoided_carbon_kg_co2e / 1000, 1)}
                      unit="tCO₂e"
                      sublabel={`NPV ${fmt(slResult.economics.npv_eur, 0)} EUR · ${slResult.binning.rejected_module_count} rejected`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Unsorted vs Matched Binning Capacity"
                  description="Weakest-module series bottleneck reduction across the retired EV module pool."
                >
                  <EChartsBase option={secondLifeComparisonOption} height={280} />
                </ChartCard>
                <ChartCard
                  title="Optimal Arbitrage Dispatch & SoC"
                  description={`Horizon savings ${fmt(slResult.dispatch.cost_savings_eur, 1)} EUR (${fmt(slResult.dispatch.equivalent_full_cycles, 2)} EFC).`}
                >
                  <EChartsBase option={secondLifeDispatchOption} height={280} />
                </ChartCard>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Matched Parallel Racks ({slResult.binning.binned_strings.length})</CardTitle>
                  <CardDescription>
                    Sorted series strings entering KKT current sharing (max KKT residual {slResult.rack_sharing.max_kkt_residual.toExponential(1)}).
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Rack ID</TableHead>
                        <TableHead>Modules</TableHead>
                        <TableHead>Usable (kWh)</TableHead>
                        <TableHead>Stranded (kWh)</TableHead>
                        <TableHead>Mean SOH</TableHead>
                        <TableHead>SOH Spread</TableHead>
                        <TableHead>Eff. R (Ω)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {slResult.binning.binned_strings.map((rack) => (
                        <TableRow key={rack.rack_id}>
                          <TableCell className="font-mono text-xs">{rack.rack_id}</TableCell>
                          <TableCell>{rack.module_count}</TableCell>
                          <TableCell className="tabular-nums">{fmt(rack.usable_capacity_kwh, 1)}</TableCell>
                          <TableCell className="tabular-nums">{fmt(rack.stranded_capacity_kwh, 2)}</TableCell>
                          <TableCell className="tabular-nums">{fmt(rack.mean_soh * 100, 1)}%</TableCell>
                          <TableCell className="tabular-nums">{fmt(rack.soh_spread * 100, 1)}%</TableCell>
                          <TableCell className="tabular-nums">{fmt(rack.effective_resistance_ohm, 4)}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          )}
        </TabsContent>

        {/* ── Tab 2: Electro-Thermal Setpoints ─────────────────────────────── */}
        <TabsContent value="bess-thermal" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Coupled Electro-Thermal BESS TMS & Pre-Cooling</CardTitle>
                  <CardDescription>
                    2-node ETD4RK thermal dynamics + Arrhenius capacity fade: fixed-setpoint baseline vs tariff-aware pre-cooling & static setpoint Pareto sweep.
                  </CardDescription>
                </div>
                {thResult?.is_sample_data && (
                  <Badge variant="warning">Sample scenario</Badge>
                )}
              </div>
            </CardHeader>
            <CardContent className="flex flex-wrap items-end gap-4">
              <Field className="w-56">
                <FieldLabel>Ambient Profile (Sample)</FieldLabel>
                <Select
                  value={thPreset}
                  onValueChange={(v) => setThPreset(v as BessThermalPreset)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="summer_peak_lfp">Summer Peak Heatwave</SelectItem>
                    <SelectItem value="hot_continental_nmc">Hot Continental Peak</SelectItem>
                    <SelectItem value="nordic_winter_lfp">Nordic Winter Sub-Zero</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field className="w-40">
                <FieldLabel>Chemistry</FieldLabel>
                <Select
                  value={thChemistry}
                  onValueChange={(v) => setThChemistry(v as BessChemistry)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="lfp">LFP</SelectItem>
                    <SelectItem value="nmc_622">NMC-622</SelectItem>
                    <SelectItem value="nmc_811">NMC-811</SelectItem>
                    <SelectItem value="lto">LTO</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field className="w-44">
                <FieldLabel>TMS Architecture</FieldLabel>
                <Select
                  value={thArchitecture}
                  onValueChange={(v) => setThArchitecture(v as BessTmsArchitecture)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="liquid_cooled">Liquid-cooled</SelectItem>
                    <SelectItem value="air_cooled">Air-cooled</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field className="w-40">
                <FieldLabel>Baseline cool (°C)</FieldLabel>
                <Input
                  type="number"
                  min={5}
                  max={45}
                  value={thBaselineCoolSp}
                  onChange={(e) => setThBaselineCoolSp(e.target.value)}
                />
              </Field>
              <Button onClick={runThermal} disabled={thBusy || !token}>
                {thBusy && <Spinner className="mr-2 size-3.5" />}
                Optimize setpoints
              </Button>
            </CardContent>
          </Card>

          {thError && (
            <Alert variant="danger">
              <AlertTitle>Electro-thermal simulation failed</AlertTitle>
              <AlertDescription className="flex items-center justify-between gap-4">
                <span>{thError}</span>
                <Button variant="outline" size="sm" onClick={runThermal}>
                  Retry
                </Button>
              </AlertDescription>
            </Alert>
          )}

          {thBusy && !thResult && (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
            </div>
          )}

          {thResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Net Savings vs Fixed"
                      value={fmt(thResult.comparison.net_savings_eur, 2)}
                      unit="EUR"
                      delta={Number(thResult.comparison.net_savings_pct.toFixed(1))}
                      sublabel={`Aux + Arrhenius (${thResult.inputs_summary.total_hours}h)`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Degradation Savings"
                      value={fmt(thResult.comparison.degradation_cost_savings_eur, 2)}
                      unit="EUR"
                      sublabel={`Fade delta ${fmt(thResult.comparison.capacity_fade_delta_pct, 4)}%`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Net RTE Delta"
                      value={`${thResult.comparison.net_rte_delta_pct >= 0 ? '+' : ''}${fmt(thResult.comparison.net_rte_delta_pct, 2)}`}
                      unit="pp"
                      sublabel={`Opt net RTE ${fmt(thResult.optimized.net_rte * 100, 1)}%`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Best Static Setpoint"
                      value={fmt(thResult.setpoint_tradeoff?.best_static_setpoint_c, 0)}
                      unit="°C"
                      sublabel={`Peak cell ${fmt(thResult.optimized.max_cell_temp_c, 1)}°C (base ${fmt(thResult.baseline.max_cell_temp_c, 1)}°C)`}
                      tone="yellow"
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Fixed Setpoint vs Pre-Cooling Cell Trajectory"
                  description="Cell temperature trajectory (°C) against outdoor ambient and optimized TMS auxiliary power (kW)."
                >
                  <EChartsBase option={thermalTrajectoryOption} height={300} />
                </ChartCard>
                <ChartCard
                  title="Static Cooling Setpoint Pareto Curve (15–35 °C)"
                  description="Tradeoff between chiller auxiliary electricity cost and Arrhenius cell degradation cost."
                >
                  <EChartsBase option={thermalParetoOption} height={300} />
                </ChartCard>
              </div>
            </>
          )}
        </TabsContent>

        {/* ── Tab 3: PV IEC 61724 Diagnostics ──────────────────────────────── */}
        <TabsContent value="pv-iec61724" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>PV IEC 61724-1 Performance & Fault Diagnostics</CardTitle>
                  <CardDescription>
                    Faiman thermal cell temperature, temperature-corrected PR&apos;STC, inverter AC saturation clipping, and automated fault classification.
                  </CardDescription>
                </div>
                <div className="flex items-center gap-2">
                  {pvResult?.is_sample_data && (
                    <Badge variant="warning">Sample scenario</Badge>
                  )}
                  {pvResult && (
                    <Badge variant={diagnosisBadgeVariant(pvResult.diagnostics.primary_diagnosis)}>
                      {diagnosisLabel(pvResult.diagnostics.primary_diagnosis)}
                    </Badge>
                  )}
                  {pvResult && (
                    <Badge variant={pvResult.reconciliation.all_checks_passed ? 'success' : 'danger'}>
                      {pvResult.reconciliation.all_checks_passed
                        ? 'IEC 61724 reconciled'
                        : 'Reconciliation mismatch'}
                    </Badge>
                  )}
                </div>
              </div>
            </CardHeader>
            <CardContent className="flex flex-wrap items-end gap-4">
              <Field className="w-56">
                <FieldLabel>Diagnostic Preset (Sample)</FieldLabel>
                <Select
                  value={pvPreset}
                  onValueChange={(v) => setPvPreset(v as PvDiagnosticPreset)}
                >
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="healthy_clear_sky">Healthy clear sky</SelectItem>
                    <SelectItem value="soiling_drift">Soiling drift</SelectItem>
                    <SelectItem value="inverter_clipping">Inverter clipping</SelectItem>
                    <SelectItem value="string_outage">String outage</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field className="w-40">
                <FieldLabel>P0 rating (kWp)</FieldLabel>
                <Input
                  type="number"
                  placeholder="Auto / 250"
                  value={pvP0Override}
                  onChange={(e) => setPvP0Override(e.target.value)}
                />
              </Field>
              <Field className="w-44">
                <FieldLabel>Inverter AC cap (kW)</FieldLabel>
                <Input
                  type="number"
                  placeholder="Preset default"
                  value={pvInverterOverride}
                  onChange={(e) => setPvInverterOverride(e.target.value)}
                />
              </Field>
              <Button onClick={runPv} disabled={pvBusy || !token}>
                {pvBusy && <Spinner className="mr-2 size-3.5" />}
                Evaluate PV array
              </Button>
            </CardContent>
          </Card>

          {pvError && (
            <Alert variant="danger">
              <AlertTitle>PV IEC 61724 analysis failed</AlertTitle>
              <AlertDescription className="flex items-center justify-between gap-4">
                <span>{pvError}</span>
                <Button variant="outline" size="sm" onClick={runPv}>
                  Retry
                </Button>
              </AlertDescription>
            </Alert>
          )}

          {pvBusy && !pvResult && (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
              <Skeleton className="h-28 rounded-xl" />
            </div>
          )}

          {pvResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Temp-Corrected PR'STC"
                      value={
                        pvResult.iec61724.pr_stc_corrected !== null
                          ? fmt(pvResult.iec61724.pr_stc_corrected * 100, 1)
                          : '—'
                      }
                      unit="%"
                      sublabel={`Raw PR ${pvResult.iec61724.performance_ratio !== null ? fmt(pvResult.iec61724.performance_ratio * 100, 1) : '—'}% · P0 ${fmt(pvResult.p0_kwp, 0)} kWp`}
                      tone="success"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Final Yield (Yf)"
                      value={fmt(pvResult.iec61724.final_yield_h, 2)}
                      unit="h"
                      sublabel={`Ref Yr ${fmt(pvResult.iec61724.reference_yield_h, 2)} h · Total ${fmt(pvResult.iec61724.ac_energy_kwh_total, 0)} kWh`}
                      tone="brand"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Peak Faiman Cell Temp"
                      value={fmt(pvResult.faiman.peak_cell_temp_c, 1)}
                      unit="°C"
                      sublabel={`Weighted avg ${fmt(pvResult.faiman.weighted_avg_cell_temp_c, 1)} °C`}
                      tone="yellow"
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Clipping / Unexplained Loss"
                      value={fmt(pvResult.clipping?.clipping_loss_kwh ?? 0, 1)}
                      unit="kWh"
                      sublabel={`Unexplained ${fmt(pvResult.diagnostics.unexplained_loss_kwh, 1)} kWh · DC/AC ${fmt(pvResult.clipping?.dc_ac_ratio, 2)}`}
                      tone={
                        pvResult.diagnostics.primary_diagnosis === 'normal' ? 'default' : 'warning'
                      }
                    />
                  </CardContent>
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Measured vs Unclipped AC Power & POA Irradiance"
                  description="Highlights midday inverter saturation clipping and sustained string output drops."
                >
                  <EChartsBase option={pvSeriesOption} height={300} />
                </ChartCard>
                <ChartCard
                  title="IEC 61724-1 Yield & Loss Cascade"
                  description={`Yield conservation residual ${pvResult.reconciliation.yield_conservation_residual_h.toExponential(1)} h.`}
                >
                  <EChartsBase option={pvYieldOption} height={300} />
                </ChartCard>
              </div>
            </>
          )}
        </TabsContent>

        {/* ── Tab 4: Site Commissioning Validation ─────────────────────────── */}
        <TabsContent value="site-validation" className="flex flex-col gap-4">
          <Card>
            <CardHeader>
              <CardTitle>Pre-Simulation Site Commissioning Checks</CardTitle>
              <CardDescription>
                Runs deterministic schema, carrier, capacity, efficiency, SoC-bound, and zero-export PV checks against a real database Environment.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-wrap items-end gap-4">
              <Field className="w-72">
                <FieldLabel>Target Environment (Database)</FieldLabel>
                <Select
                  value={
                    selectedEnvId !== 'none'
                      ? selectedEnvId
                      : environments[0]
                        ? String(environments[0].id)
                        : 'none'
                  }
                  onValueChange={(val) => {
                    setSelectedEnvId(val)
                    if (val !== 'none') {
                      void runSiteValidation(Number(val))
                    }
                  }}
                >
                  <SelectTrigger>
                    <SelectValue placeholder="Choose a saved environment" />
                  </SelectTrigger>
                  <SelectContent>
                    {environments.length === 0 ? (
                      <SelectItem value="none">No environments available</SelectItem>
                    ) : (
                      environments.map((env) => (
                        <SelectItem key={env.id} value={String(env.id)}>
                          {env.name} ({env.country})
                        </SelectItem>
                      ))
                    )}
                  </SelectContent>
                </Select>
              </Field>
              <Button
                onClick={() => {
                  const target =
                    parsedEnvId ?? (environments.length > 0 ? environments[0].id : null)
                  if (target !== null) void runSiteValidation(target)
                }}
                disabled={
                  siteBusy ||
                  !token ||
                  siteTargetId === null
                }
              >
                {siteBusy && <Spinner className="mr-2 size-3.5" />}
                Validate site model
              </Button>
            </CardContent>
          </Card>

          {siteError && (
            <Alert variant="danger">
              <AlertTitle>Site commissioning validation failed</AlertTitle>
              <AlertDescription>{siteError}</AlertDescription>
            </Alert>
          )}

          {environments.length === 0 && envsLoaded && !siteResult && (
            <EmptyState
              title="No saved environments found"
              description="Create an environment with buildings and energy assets to run pre-simulation commissioning diagnostics."
            />
          )}

          {siteResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Commissioning Verdict"
                      value={siteResult.valid ? 'PASS' : 'BLOCKED'}
                      sublabel={`${siteResult.environment_name} (${siteResult.country})`}
                      tone={siteResult.valid ? 'success' : 'danger'}
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Blocking Errors"
                      value={String(siteResult.error_count)}
                      sublabel="Must resolve before simulation"
                      tone={siteResult.error_count > 0 ? 'danger' : 'success'}
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Warnings"
                      value={String(siteResult.warning_count)}
                      sublabel="Advisory checks"
                      tone={siteResult.warning_count > 0 ? 'warning' : 'default'}
                    />
                  </CardContent>
                </Card>
                <Card>
                  <CardContent className="pt-4">
                    <CardStat
                      label="Topology Scope"
                      value={`${siteResult.asset_count} assets`}
                      sublabel={`${siteResult.building_count} buildings · Export limit ${siteResult.grid_export_limit_kw !== null ? `${fmt(siteResult.grid_export_limit_kw, 0)} kW` : 'unbounded'}`}
                      tone="blue"
                    />
                  </CardContent>
                </Card>
              </div>

              <Card>
                <CardHeader>
                  <CardTitle>Commissioning Findings ({siteResult.issues.length})</CardTitle>
                  <CardDescription>
                    Sorted deterministically by rule code, target asset ID, and severity.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {siteResult.issues.length === 0 ? (
                    <EmptyState
                      title="All commissioning checks passed"
                      description="No blocking errors or advisory warnings were detected for this environment."
                    />
                  ) : (
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Severity</TableHead>
                          <TableHead>Rule Code</TableHead>
                          <TableHead>Target ID</TableHead>
                          <TableHead>Diagnostic Message</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {siteResult.issues.map((issue) => (
                          <TableRow key={`${issue.code}-${issue.target_id}-${issue.severity}`}>
                            <TableCell>
                              <Badge variant={issue.severity === 'error' ? 'danger' : 'warning'}>
                                {issue.severity}
                              </Badge>
                            </TableCell>
                            <TableCell className="font-mono text-xs">{issue.code}</TableCell>
                            <TableCell className="font-mono text-xs">{issue.target_id}</TableCell>
                            <TableCell>{issue.message}</TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  )}
                </CardContent>
              </Card>
            </>
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
