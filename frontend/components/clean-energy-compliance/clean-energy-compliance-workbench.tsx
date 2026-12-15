'use client'

import { useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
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
  DocumentsIcon,
  Field,
  FieldLabel,
  Input,
  PageHeader,
  Progress,
  RedoWorkbenchIcon,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SunWorkbenchIcon,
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
  type BadgeVariant,
} from '@/components/ui'
import {
  evaluateEpbdSri,
  evaluateHourlyGoo,
  evaluatePpaHedge,
  getEnvironments,
  getSriCatalogue,
  type Environment,
  type EpbdComplianceGate,
  type EpbdPreset,
  type EpbdSriResponse,
  type HourlyGooPreset,
  type HourlyGooResponse,
  type PpaHedgePreset,
  type PpaHedgeResponse,
  type SriCatalogueResponse,
} from '@/lib/api'
import type { EnvironmentHydrationInfo } from '@/lib/api/clean-energy-compliance'

type ComplianceTab = 'epbd-sri' | 'hourly-goo' | 'ppa-hedge'

const NO_ENVIRONMENT = '__sample__'

const EPBD_PRESETS: { value: EpbdPreset; label: string; region: string }[] = [
  { value: 'nl_campus', label: 'NL Innovation Campus (Existing Office)', region: 'NL' },
  { value: 'se_office', label: 'SE Municipal Office (Public Building)', region: 'SE' },
  { value: 'be_industrial', label: 'BE Logistics & Research Hub', region: 'BE' },
]

const GOO_PRESETS: { value: HourlyGooPreset; label: string; zone: string }[] = [
  { value: 'nl_campus_247', label: 'NL Campus Solar + Offshore Wind + BESS', zone: 'NL' },
  { value: 'se_nordic_247', label: 'SE3 Municipal Wind + PV + BESS', zone: 'SE3' },
  { value: 'be_industrial_247', label: 'BE Industrial PV + Offshore Wind + BESS', zone: 'BE' },
]

const PPA_PRESETS: { value: PpaHedgePreset; label: string; badge: string }[] = [
  { value: 'pap_ppa', label: 'Pay-as-Produced Solar PPA (Zero-Floor)', badge: 'EFET PaP' },
  { value: 'baseload_ppa', label: 'Baseload Corporate PPA (6h Streak Rule)', badge: 'Baseload' },
  { value: 'two_way_cfd_collar', label: 'EU EMD Two-Way CfD (Deadband Collar)', badge: '2-Way CfD' },
  { value: 'multi_contract_overlay', label: 'Stacked PaP PPA + Two-Way CfD Overlay', badge: 'Overlay' },
]

const DOMAIN_LABELS: Record<string, string> = {
  heating: 'Heating',
  dhw: 'Domestic Hot Water',
  cooling: 'Cooling',
  ventilation: 'Ventilation',
  lighting: 'Lighting',
  dynamic_envelope: 'Dynamic Envelope',
  electricity: 'Electricity & Storage',
  ev_charging: 'EV Charging',
  monitoring_control: 'Monitoring & Control',
}

const PILLAR_LABELS: Record<string, string> = {
  energy_performance_operation: 'Energy Performance & Operation',
  response_to_occupant_needs: 'Response to Occupant Needs',
  energy_flexibility: 'Energy Flexibility & Grid Readiness',
}

function fmtPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${value.toFixed(digits)}%`
}

function fmtEur(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const sign = value < 0 ? '-' : ''
  return `${sign}€${Math.abs(value).toLocaleString('en-IE', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`
}

function fmtSignedEur(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : value < 0 ? '-' : ''
  return `${sign}€${Math.abs(value).toLocaleString('en-IE', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`
}

function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-IE', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function gateBadgeVariant(status: EpbdComplianceGate['status']): BadgeVariant {
  switch (status) {
    case 'compliant':
      return 'success'
    case 'non_compliant':
      return 'danger'
    case 'upcoming':
      return 'warning'
    default:
      return 'neutral'
  }
}

function sriClassVariant(sriClass: string | null | undefined): BadgeVariant {
  if (!sriClass) return 'neutral'
  if (sriClass === 'A' || sriClass === 'B') return 'success'
  if (sriClass === 'C' || sriClass === 'D') return 'warning'
  return 'danger'
}

function HydrationBanner({
  hydration,
  isSample,
}: {
  hydration: EnvironmentHydrationInfo | null
  isSample: boolean
}) {
  if (!hydration && !isSample) return null
  return (
    <Alert variant={hydration ? 'info' : 'neutral'} size="compact">
      <div className="flex flex-wrap items-center gap-2">
        {isSample && (
          <Badge variant="warning" size="sm">
            Sample scenario (labelled)
          </Badge>
        )}
        {hydration && (
          <Badge variant="brand" size="sm">
            DB Environment: {hydration.environment_name} ({hydration.country} → {hydration.bidding_zone})
          </Badge>
        )}
        {hydration && (
          <Text as="span" size="xs" tone="soft">
            {hydration.building_count} building(s), {fmtNum(hydration.total_floor_area_m2, 0)} m² · PV{' '}
            {fmtNum(hydration.solar_pv_kw, 1)} kW ({fmtNum(hydration.solar_pv_mw, 3)} MW) · BESS{' '}
            {fmtNum(hydration.battery_power_kw, 1)} kW / {fmtNum(hydration.battery_energy_kwh, 1)} kWh (
            {fmtNum(hydration.battery_power_mw, 3)} MW / {fmtNum(hydration.battery_energy_mwh, 3)} MWh)
          </Text>
        )}
        {!hydration && isSample && (
          <Text as="span" size="xs" tone="soft">
            Deterministic NL/SE/BE sample profile active. Select a workspace environment above to hydrate
            persisted building areas and PV/BESS capacities.
          </Text>
        )}
      </div>
    </Alert>
  )
}

export function CleanEnergyComplianceWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken

  const [activeTab, setActiveTab] = useState<ComplianceTab>('epbd-sri')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [environmentsError, setEnvironmentsError] = useState<string | null>(null)
  const [selectedEnvValue, setSelectedEnvValue] = useState<string>(NO_ENVIRONMENT)

  // Tab 1: EPBD 2024/1275 SRI
  const [epbdPreset, setEpbdPreset] = useState<EpbdPreset>('nl_campus')
  const [epbdBudget, setEpbdBudget] = useState<string>('85000')
  const [epbdYear, setEpbdYear] = useState<string>('2026')
  const [sriCatalogue, setSriCatalogue] = useState<SriCatalogueResponse | null>(null)
  const [epbdResult, setEpbdResult] = useState<EpbdSriResponse | null>(null)
  const [epbdLoading, setEpbdLoading] = useState(false)
  const [epbdError, setEpbdError] = useState<string | null>(null)

  // Tab 2: 24/7 Hourly GoO / CFE
  const [gooPreset, setGooPreset] = useState<HourlyGooPreset>('nl_campus_247')
  const [gooHorizon, setGooHorizon] = useState<string>('168')
  const [gooTargetCfe, setGooTargetCfe] = useState<string>('90')
  const [gooRfnboMode, setGooRfnboMode] = useState<'hourly' | 'monthly'>('hourly')
  const [gooEnableStorage, setGooEnableStorage] = useState<boolean>(true)
  const [gooResult, setGooResult] = useState<HourlyGooResponse | null>(null)
  const [gooLoading, setGooLoading] = useState(false)
  const [gooError, setGooError] = useState<string | null>(null)

  // Tab 3: PPA & Two-Way CfD Hedge Risk
  const [ppaPreset, setPpaPreset] = useState<PpaHedgePreset>('two_way_cfd_collar')
  const [ppaHorizon, setPpaHorizon] = useState<string>('168')
  const [ppaStrike, setPpaStrike] = useState<string>('')
  const [ppaHedgeRatio, setPpaHedgeRatio] = useState<string>('')
  const [ppaResult, setPpaResult] = useState<PpaHedgeResponse | null>(null)
  const [ppaLoading, setPpaLoading] = useState(false)
  const [ppaError, setPpaError] = useState<string | null>(null)

  const selectedEnvId = selectedEnvValue === NO_ENVIRONMENT ? null : Number(selectedEnvValue)

  // Load user's DB environments once authenticated (StrictMode-safe cleanup)
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((list) => {
        if (!cancelled) {
          setEnvironments(list)
          setEnvironmentsError(null)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setEnvironmentsError(
            err instanceof Error ? err.message : 'Unable to load environments',
          )
        }
      })
    return () => {
      cancelled = true
    }
  }, [token])

  // Load SRI catalogue metadata once authenticated (StrictMode-safe)
  useEffect(() => {
    if (!token || sriCatalogue !== null) return
    let cancelled = false
    getSriCatalogue(token, 'A')
      .then((cat) => {
        if (!cancelled) setSriCatalogue(cat)
      })
      .catch(() => {
        // Non-blocking metadata helper
      })
    return () => {
      cancelled = true
    }
  }, [token, sriCatalogue])

  // StrictMode-safe auto-load for Tab 1 (committed React state guard, no premature ref lock)
  useEffect(() => {
    if (!token || activeTab !== 'epbd-sri' || epbdResult !== null || epbdError !== null) {
      return
    }
    let cancelled = false
    const parsedBudget = Number(epbdBudget)
    const parsedYear = Number(epbdYear)
    evaluateEpbdSri(token, {
      preset: epbdPreset,
      environment_id: selectedEnvId,
      budget_eur_override: Number.isFinite(parsedBudget) && parsedBudget >= 0 ? parsedBudget : null,
      assessment_year_override:
        Number.isInteger(parsedYear) && parsedYear >= 2020 && parsedYear <= 2100 ? parsedYear : null,
    })
      .then((res) => {
        if (!cancelled) {
          setEpbdResult(res)
          setEpbdError(null)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setEpbdError(err instanceof Error ? err.message : 'EPBD SRI assessment failed')
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, epbdResult, epbdError, epbdPreset, selectedEnvId, epbdBudget, epbdYear])

  // StrictMode-safe auto-load for Tab 2
  useEffect(() => {
    if (!token || activeTab !== 'hourly-goo' || gooResult !== null || gooError !== null) {
      return
    }
    let cancelled = false
    const horizon = Math.min(720, Math.max(24, Number(gooHorizon) || 168))
    const targetPct = Math.min(100, Math.max(0, Number(gooTargetCfe) || 90))
    evaluateHourlyGoo(token, {
      preset: gooPreset,
      environment_id: selectedEnvId,
      horizon_hours: horizon,
      disable_storage: !gooEnableStorage,
      compliance: {
        target_cfe_score: targetPct / 100,
        require_bidding_zone_match: true,
        require_additionality: true,
        rfnbo_temporal_mode: gooRfnboMode,
      },
      include_timeseries: true,
    })
      .then((res) => {
        if (!cancelled) {
          setGooResult(res)
          setGooError(null)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setGooError(err instanceof Error ? err.message : '24/7 GoO evaluation failed')
        }
      })
    return () => {
      cancelled = true
    }
  }, [
    token,
    activeTab,
    gooResult,
    gooError,
    gooPreset,
    selectedEnvId,
    gooHorizon,
    gooTargetCfe,
    gooRfnboMode,
    gooEnableStorage,
  ])

  // StrictMode-safe auto-load for Tab 3
  useEffect(() => {
    if (!token || activeTab !== 'ppa-hedge' || ppaResult !== null || ppaError !== null) {
      return
    }
    let cancelled = false
    const horizon = Math.min(720, Math.max(24, Number(ppaHorizon) || 168))
    evaluatePpaHedge(token, {
      preset: ppaPreset,
      environment_id: selectedEnvId,
      horizon_hours: horizon,
    })
      .then((res) => {
        if (!cancelled) {
          setPpaResult(res)
          setPpaError(null)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setPpaError(err instanceof Error ? err.message : 'PPA/CfD hedge evaluation failed')
        }
      })
    return () => {
      cancelled = true
    }
  }, [token, activeTab, ppaResult, ppaError, ppaPreset, selectedEnvId, ppaHorizon])

  const isEpbdBusy =
    epbdLoading || (Boolean(token) && activeTab === 'epbd-sri' && epbdResult === null && epbdError === null)
  const isGooBusy =
    gooLoading || (Boolean(token) && activeTab === 'hourly-goo' && gooResult === null && gooError === null)
  const isPpaBusy =
    ppaLoading || (Boolean(token) && activeTab === 'ppa-hedge' && ppaResult === null && ppaError === null)

  async function runEpbdAssessment(overrideEnvId?: number | null) {
    if (!token) return
    const envId = overrideEnvId !== undefined ? overrideEnvId : selectedEnvId
    setEpbdLoading(true)
    setEpbdError(null)
    try {
      const parsedBudget = Number(epbdBudget)
      const parsedYear = Number(epbdYear)
      const res = await evaluateEpbdSri(token, {
        preset: epbdPreset,
        environment_id: envId,
        budget_eur_override:
          epbdBudget.trim() !== '' && Number.isFinite(parsedBudget) && parsedBudget >= 0
            ? parsedBudget
            : null,
        assessment_year_override:
          Number.isInteger(parsedYear) && parsedYear >= 2020 && parsedYear <= 2100
            ? parsedYear
            : null,
      })
      setEpbdResult(res)
    } catch (err: unknown) {
      setEpbdError(err instanceof Error ? err.message : 'EPBD SRI assessment failed')
    } finally {
      setEpbdLoading(false)
    }
  }

  async function runHourlyGoo(overrideEnvId?: number | null) {
    if (!token) return
    const envId = overrideEnvId !== undefined ? overrideEnvId : selectedEnvId
    setGooLoading(true)
    setGooError(null)
    try {
      const horizon = Math.min(720, Math.max(24, Number(gooHorizon) || 168))
      const targetPct = Math.min(100, Math.max(0, Number(gooTargetCfe) || 90))
      const res = await evaluateHourlyGoo(token, {
        preset: gooPreset,
        environment_id: envId,
        horizon_hours: horizon,
        disable_storage: !gooEnableStorage,
        compliance: {
          target_cfe_score: targetPct / 100,
          require_bidding_zone_match: true,
          require_additionality: true,
          rfnbo_temporal_mode: gooRfnboMode,
        },
        include_timeseries: true,
      })
      setGooResult(res)
    } catch (err: unknown) {
      setGooError(err instanceof Error ? err.message : '24/7 GoO evaluation failed')
    } finally {
      setGooLoading(false)
    }
  }

  async function runPpaHedge(overrideEnvId?: number | null) {
    if (!token) return
    const envId = overrideEnvId !== undefined ? overrideEnvId : selectedEnvId
    setPpaLoading(true)
    setPpaError(null)
    try {
      const horizon = Math.min(720, Math.max(24, Number(ppaHorizon) || 168))
      const parsedStrike = ppaStrike.trim() !== '' ? Number(ppaStrike) : null
      const parsedRatio = ppaHedgeRatio.trim() !== '' ? Number(ppaHedgeRatio) : null
      const payload: Parameters<typeof evaluatePpaHedge>[1] = {
        preset: ppaPreset,
        environment_id: envId,
        horizon_hours: horizon,
      }
      if (parsedStrike !== null && Number.isFinite(parsedStrike) && ppaPreset !== 'multi_contract_overlay') {
        payload.strike_eur_per_mwh = parsedStrike
        if (ppaPreset === 'two_way_cfd_collar') {
          payload.collar_low_eur_per_mwh = Math.max(0, parsedStrike - 10)
          payload.collar_high_eur_per_mwh = parsedStrike + 15
        }
      }
      if (
        parsedRatio !== null &&
        Number.isFinite(parsedRatio) &&
        parsedRatio >= 0 &&
        parsedRatio <= 1 &&
        ppaPreset === 'pap_ppa'
      ) {
        payload.hedge_ratio = parsedRatio
      }
      const res = await evaluatePpaHedge(token, payload)
      setPpaResult(res)
    } catch (err: unknown) {
      setPpaError(err instanceof Error ? err.message : 'PPA/CfD hedge evaluation failed')
    } finally {
      setPpaLoading(false)
    }
  }

  function handleEnvironmentChange(value: string) {
    setSelectedEnvValue(value)
    const nextEnvId = value === NO_ENVIRONMENT ? null : Number(value)
    // Clear cached non-active tabs so switching tabs re-hydrates against the selected environment
    if (activeTab === 'epbd-sri') {
      setGooResult(null)
      setPpaResult(null)
      void runEpbdAssessment(nextEnvId)
    } else if (activeTab === 'hourly-goo') {
      setEpbdResult(null)
      setPpaResult(null)
      void runHourlyGoo(nextEnvId)
    } else {
      setEpbdResult(null)
      setGooResult(null)
      void runPpaHedge(nextEnvId)
    }
  }

  // ── Chart Options ──────────────────────────────────────────────────────────

  const sriDomainOption = useMemo<EChartsOption>(() => {
    if (!epbdResult) return {}
    const domainKeys = Object.keys(epbdResult.sri.domain_scores_pct)
    const labels = domainKeys.map((k) => DOMAIN_LABELS[k] ?? k)
    const baselineVals = domainKeys.map((k) =>
      Number((epbdResult.sri.domain_scores_pct[k] ?? 0).toFixed(1)),
    )
    const postScores = epbdResult.retrofit_optimization?.optimal_portfolio?.post_retrofit_sri?.domain_scores_pct
    const postVals = postScores
      ? domainKeys.map((k) => Number((postScores[k] ?? 0).toFixed(1)))
      : null

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0 },
      grid: { left: 145, right: 24, top: 16, bottom: 36 },
      xAxis: { type: 'value', min: 0, max: 100, name: 'SRI (%)', nameLocation: 'middle', nameGap: 22 },
      yAxis: { type: 'category', data: labels },
      series: [
        {
          name: 'Baseline SRI (%)',
          type: 'bar',
          data: baselineVals,
          barMaxWidth: 14,
        },
        ...(postVals
          ? [
              {
                name: 'Post-Retrofit SRI (%)',
                type: 'bar' as const,
                data: postVals,
                barMaxWidth: 14,
              },
            ]
          : []),
      ],
    }
  }, [epbdResult])

  const hourlyGooOption = useMemo<EChartsOption>(() => {
    const ts = gooResult?.timeseries
    if (!ts) return {}
    const n = ts.portfolio_load_mwh.length
    const hours = Array.from({ length: n }, (_, idx) => `H${idx + 1}`)
    const netShift = ts.storage_discharge_mwh.map(
      (dis, idx) => Number((dis - (ts.storage_charge_mwh[idx] ?? 0)).toFixed(3)),
    )

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 56, right: 24, top: 20, bottom: 52 },
      dataZoom: n > 72 ? [{ type: 'inside' }, { type: 'slider', height: 18, bottom: 26 }] : undefined,
      xAxis: { type: 'category', data: hours },
      yAxis: { type: 'value', name: 'MWh / h' },
      series: [
        {
          name: 'Corporate Load (MWh)',
          type: 'line',
          smooth: false,
          showSymbol: false,
          data: ts.portfolio_load_mwh.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'Eligible Renewables (MWh)',
          type: 'line',
          smooth: false,
          showSymbol: false,
          areaStyle: { opacity: 0.14 },
          data: ts.portfolio_eligible_renewable_mwh.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'Optimized Unmatched Residual (MWh)',
          type: 'bar',
          barMaxWidth: 8,
          data: ts.optimized_unmatched_mwh.map((v) => Number(v.toFixed(3))),
        },
        {
          name: 'Storage Shift (+Dis / -Chg MWh)',
          type: 'line',
          smooth: false,
          showSymbol: false,
          data: netShift,
        },
      ],
    }
  }, [gooResult])

  const ppaBucketOption = useMemo<EChartsOption>(() => {
    if (!ppaResult) return {}
    const labels = ppaResult.merchant_bucket_cashflows_eur.map(
      (_, idx) => `Day ${idx + 1}`,
    )
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0 },
      grid: { left: 72, right: 24, top: 20, bottom: 38 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'EUR / bucket' },
      series: [
        {
          name: 'Merchant Baseline (€)',
          type: 'bar',
          barMaxWidth: 22,
          data: ppaResult.merchant_bucket_cashflows_eur.map((v) => Math.round(v)),
        },
        {
          name: 'Hedged Portfolio (€)',
          type: 'bar',
          barMaxWidth: 22,
          data: ppaResult.hedged_bucket_cashflows_eur.map((v) => Math.round(v)),
        },
      ],
    }
  }, [ppaResult])

  return (
    <DashboardPageShell>
      <div className="flex flex-col gap-6">
        <PageHeader
          eyebrow="EU Regulatory Readiness"
          title="Clean-Energy Compliance Studio"
          description="Screen buildings under EPBD (EU) 2024/1275 & Smart Readiness Indicator (EU) 2020/2155, quantify 24/7 hourly CFE / RFNBO GoO matching vs annual greenwashing gaps, and stress-test EFET PPA & Two-Way CfD revenue hedging."
          icon={<DocumentsIcon aria-hidden="true" />}
          badge={
            sriCatalogue ? (
              <Badge variant="info" size="sm">
                SRI Method {sriCatalogue.method}: {sriCatalogue.service_count} services
              </Badge>
            ) : undefined
          }
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-64">
                <Select value={selectedEnvValue} onValueChange={handleEnvironmentChange}>
                  <SelectTrigger aria-label="Select environment for hydration">
                    <SelectValue placeholder="Sample scenario (labelled)" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NO_ENVIRONMENT}>Sample scenario (labelled)</SelectItem>
                    {environments.map((env) => (
                      <SelectItem key={env.id} value={String(env.id)}>
                        {env.name} ({env.country})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          }
        />

        {environmentsError && (
          <Alert variant="warning" size="compact">
            <AlertTitle>Workspace environments unavailable</AlertTitle>
            <AlertDescription>
              {environmentsError}. Labelled NL/SE/BE sample scenarios remain ready to run.
            </AlertDescription>
          </Alert>
        )}

        <Tabs
          value={activeTab}
          onValueChange={(next) => setActiveTab(next as ComplianceTab)}
        >
          <TabsList>
            <TabsTrigger value="epbd-sri">
              <DocumentsIcon className="size-4" aria-hidden="true" />
              EPBD 2024/1275 SRI &amp; Retrofits
            </TabsTrigger>
            <TabsTrigger value="hourly-goo">
              <SunWorkbenchIcon className="size-4" aria-hidden="true" />
              24/7 Hourly GoO / CFE Matching
            </TabsTrigger>
            <TabsTrigger value="ppa-hedge">
              <CompareRunsIcon className="size-4" aria-hidden="true" />
              PPA &amp; Two-Way CfD Hedge Risk
            </TabsTrigger>
          </TabsList>

          {/* ── TAB 1: EPBD 2024/1275 SRI & RETROFIT PLANNER ──────────────────── */}
          <TabsContent value="epbd-sri" className="flex flex-col gap-5">
            <Card>
              <CardHeader>
                <CardTitle>EPBD 2024/1275 &amp; SRI Assessment Controls</CardTitle>
                <CardDescription>
                  Evaluate baseline EU 2020/2155 SRI across 9 technical domains, check Art. 10/11/13/14
                  deadlines, and select budget-optimal retrofit packages.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-wrap items-end gap-4">
                <Field className="min-w-56 flex-1">
                  <FieldLabel htmlFor="epbd-preset">Reference Scenario (Sample)</FieldLabel>
                  <Select
                    value={epbdPreset}
                    onValueChange={(v) => setEpbdPreset(v as EpbdPreset)}
                  >
                    <SelectTrigger id="epbd-preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {EPBD_PRESETS.map((p) => (
                        <SelectItem key={p.value} value={p.value}>
                          {p.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field className="w-40">
                  <FieldLabel htmlFor="epbd-budget">Retrofit Budget (€)</FieldLabel>
                  <Input
                    id="epbd-budget"
                    type="number"
                    min={0}
                    step={5000}
                    value={epbdBudget}
                    onChange={(e) => setEpbdBudget(e.target.value)}
                  />
                </Field>

                <Field className="w-36">
                  <FieldLabel htmlFor="epbd-year">Assessment Year</FieldLabel>
                  <Select value={epbdYear} onValueChange={setEpbdYear}>
                    <SelectTrigger id="epbd-year">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="2025">2025</SelectItem>
                      <SelectItem value="2026">2026</SelectItem>
                      <SelectItem value="2027">2027</SelectItem>
                      <SelectItem value="2029">2029</SelectItem>
                      <SelectItem value="2030">2030</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Button
                  type="button"
                  onClick={() => void runEpbdAssessment()}
                  disabled={isEpbdBusy || !token}
                >
                  <RedoWorkbenchIcon className="size-3.5" aria-hidden="true" />
                  {isEpbdBusy ? 'Evaluating…' : 'Run EPBD & SRI'}
                </Button>
              </CardContent>
            </Card>

            {epbdError && (
              <Alert
                variant="danger"
                action={
                  <Button type="button" size="sm" onClick={() => void runEpbdAssessment()}>
                    Retry
                  </Button>
                }
              >
                <AlertTitle>EPBD SRI assessment failed</AlertTitle>
                <AlertDescription>{epbdError}</AlertDescription>
              </Alert>
            )}

            {epbdResult && (
              <>
                <HydrationBanner hydration={epbdResult.hydration} isSample={epbdResult.is_sample} />

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="Baseline SRI Score"
                        value={fmtPct(epbdResult.summary.sri_pct)}
                        sublabel={`${epbdResult.sri.country} · Method ${epbdResult.sri.method}`}
                        tone="blue"
                        icon={<DocumentsIcon aria-hidden="true" />}
                      />
                      <div className="mt-2">
                        <Badge variant={sriClassVariant(epbdResult.summary.sri_class)} size="sm">
                          Class {epbdResult.summary.sri_class}
                        </Badge>
                      </div>
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="Post-Retrofit SRI"
                        value={fmtPct(epbdResult.summary.post_retrofit_sri_pct)}
                        delta={
                          epbdResult.retrofit_optimization?.optimal_portfolio
                            ? `+${epbdResult.retrofit_optimization.optimal_portfolio.delta_sri_pct.toFixed(1)} pp`
                            : undefined
                        }
                        sublabel={
                          epbdResult.summary.post_retrofit_sri_class
                            ? `Upgraded to Class ${epbdResult.summary.post_retrofit_sri_class}`
                            : 'No retrofits selected'
                        }
                        tone="success"
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="EPBD 2024/1275 Status"
                        value={
                          epbdResult.summary.epbd_overall_compliant
                            ? 'Compliant'
                            : 'Gaps Found'
                        }
                        sublabel={
                          epbdResult.epbd_compliance
                            ? `${epbdResult.epbd_compliance.compliance_gaps.length} gap(s) in ${epbdResult.epbd_compliance.assessment_year}`
                            : 'Not screened'
                        }
                        tone={epbdResult.summary.epbd_overall_compliant ? 'success' : 'warning'}
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="Optimal Retrofit CAPEX"
                        value={fmtEur(
                          epbdResult.retrofit_optimization?.optimal_portfolio?.total_capex_eur,
                        )}
                        sublabel={
                          epbdResult.retrofit_optimization?.optimal_portfolio
                            ?.portfolio_simple_payback_years != null
                            ? `Simple payback ${epbdResult.retrofit_optimization.optimal_portfolio.portfolio_simple_payback_years.toFixed(1)} yr`
                            : 'Budget portfolio'
                        }
                        tone="brand"
                      />
                    </CardContent>
                  </Card>
                </div>

                <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
                  <ChartCard
                    title="9-Domain EU SRI Profile"
                    description="Baseline vs optimal budget-constrained retrofit domain readiness (%)."
                  >
                    <EChartsBase option={sriDomainOption} height={340} loading={isEpbdBusy} />
                  </ChartCard>

                  <Card>
                    <CardHeader>
                      <CardTitle>EPBD 2024/1275 Statutory Gates &amp; SRI Pillars</CardTitle>
                      <CardDescription>
                        Art. 13 BACS, Art. 10 Solar, Art. 14 EV Charging, and Art. 11 ZEB compliance
                        screened alongside the 3 Annex V SRI pillars.
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="flex flex-col gap-4">
                      {epbdResult.epbd_compliance && (
                        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                          {(
                            [
                              ['Art. 13 BACS', epbdResult.epbd_compliance.bacs],
                              ['Art. 10 Solar', epbdResult.epbd_compliance.solar],
                              ['Art. 14 EV Charging', epbdResult.epbd_compliance.ev_charging],
                              ['Art. 11 ZEB', epbdResult.epbd_compliance.zeb],
                            ] as const
                          ).map(([label, gate]) => (
                            <Card
                              key={label}
                              surface="subtle"
                              className="flex items-center justify-between px-3 py-2.5"
                            >
                              <div className="flex flex-col">
                                <Text as="span" size="xs" weight="semibold">
                                  {label}
                                </Text>
                                <Text as="span" variant="caption">
                                  {gate.deadline_year
                                    ? `Deadline ${gate.deadline_year}`
                                    : 'No active threshold'}
                                </Text>
                              </div>
                              <Badge variant={gateBadgeVariant(gate.status)} size="sm">
                                {gate.status.replace('_', ' ')}
                              </Badge>
                            </Card>
                          ))}
                        </div>
                      )}

                      <div className="flex flex-col gap-2.5 pt-1">
                        <Text as="p" size="xs" weight="semibold" tone="soft">
                          Annex V Functionality Pillars (1/3 weight each)
                        </Text>
                        {Object.entries(epbdResult.sri.pillar_scores_pct).map(([key, score]) => (
                          <div key={key} className="flex flex-col gap-1">
                            <div className="flex items-center justify-between text-xs">
                              <Text as="span" size="xs">
                                {PILLAR_LABELS[key] ?? key}
                              </Text>
                              <Text as="span" size="xs" mono>
                                {fmtPct(score)}
                              </Text>
                            </div>
                            <Progress value={score ?? 0} size="sm" />
                          </div>
                        ))}
                      </div>

                      {epbdResult.epbd_compliance &&
                        epbdResult.epbd_compliance.compliance_gaps.length > 0 && (
                          <Alert variant="warning" size="compact">
                            <AlertTitle>Priority Compliance Remediation</AlertTitle>
                            <AlertDescription>
                              <ul className="mt-1 list-disc space-y-1 pl-4 text-xs">
                                {epbdResult.epbd_compliance.compliance_gaps.map((gap, idx) => (
                                  <li key={`${gap.article}-${idx}`}>
                                    <strong>{gap.article}:</strong> {gap.remediation}
                                  </li>
                                ))}
                              </ul>
                            </AlertDescription>
                          </Alert>
                        )}
                    </CardContent>
                  </Card>
                </div>

                {epbdResult.retrofit_optimization && (
                  <Card>
                    <CardHeader>
                      <CardTitle>Budget-Optimal Retrofit Package Ranking</CardTitle>
                      <CardDescription>
                        Ranked by marginal SRI gain per €1,000 CAPEX ({epbdResult.retrofit_optimization.optimizer_method.replace(/_/g, ' ')}).
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      <Table>
                        <TableHeader>
                          <TableRow>
                            <TableHead>Package</TableHead>
                            <TableHead>Portfolio</TableHead>
                            <TableHead className="text-right">CAPEX</TableHead>
                            <TableHead className="text-right">Annual Savings</TableHead>
                            <TableHead className="text-right">Δ SRI</TableHead>
                            <TableHead className="text-right">Post Class</TableHead>
                            <TableHead className="text-right">SRI pts / €1k</TableHead>
                            <TableHead className="text-right">Payback</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {epbdResult.retrofit_optimization.ranked_packages.map((pkg) => (
                            <TableRow key={pkg.package_id}>
                              <TableCell className="font-medium">{pkg.name}</TableCell>
                              <TableCell>
                                <Badge variant={pkg.selected ? 'success' : 'neutral'} size="sm">
                                  {pkg.selected ? 'Selected' : 'Candidate'}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {fmtEur(pkg.capex_eur)}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {fmtEur(pkg.annual_energy_savings_eur)}/yr
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                +{pkg.delta_sri_pct.toFixed(1)} pp
                              </TableCell>
                              <TableCell className="text-right">
                                <Badge variant={sriClassVariant(pkg.post_upgrade_sri_class)} size="sm">
                                  {pkg.post_upgrade_sri_class}
                                </Badge>
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {pkg.sri_points_per_1000_eur !== null
                                  ? pkg.sri_points_per_1000_eur.toFixed(2)
                                  : '—'}
                              </TableCell>
                              <TableCell className="text-right font-mono">
                                {pkg.simple_payback_years !== null
                                  ? `${pkg.simple_payback_years.toFixed(1)} yr`
                                  : '—'}
                              </TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </CardContent>
                  </Card>
                )}
              </>
            )}
          </TabsContent>

          {/* ── TAB 2: 24/7 HOURLY GOO / CFE MATCHING ─────────────────────────── */}
          <TabsContent value="hourly-goo" className="flex flex-col gap-5">
            <Card>
              <CardHeader>
                <CardTitle>24/7 Hourly CFE &amp; RFNBO GoO Portfolio Controls</CardTitle>
                <CardDescription>
                  Compare hourly carbon-free matching against monthly and annual volumetric accounting,
                  quantify storage time-shifting uplift (MW / MWh), and verify EU RFNBO compliance.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-wrap items-end gap-4">
                <Field className="min-w-56 flex-1">
                  <FieldLabel htmlFor="goo-preset">Portfolio Scenario (Sample)</FieldLabel>
                  <Select
                    value={gooPreset}
                    onValueChange={(v) => setGooPreset(v as HourlyGooPreset)}
                  >
                    <SelectTrigger id="goo-preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {GOO_PRESETS.map((p) => (
                        <SelectItem key={p.value} value={p.value}>
                          {p.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field className="w-36">
                  <FieldLabel htmlFor="goo-horizon">Horizon</FieldLabel>
                  <Select value={gooHorizon} onValueChange={setGooHorizon}>
                    <SelectTrigger id="goo-horizon">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="72">72 h (3 days)</SelectItem>
                      <SelectItem value="168">168 h (7 days)</SelectItem>
                      <SelectItem value="336">336 h (14 days)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Field className="w-32">
                  <FieldLabel htmlFor="goo-target">Target CFE (%)</FieldLabel>
                  <Input
                    id="goo-target"
                    type="number"
                    min={0}
                    max={100}
                    value={gooTargetCfe}
                    onChange={(e) => setGooTargetCfe(e.target.value)}
                  />
                </Field>

                <Field className="w-36">
                  <FieldLabel htmlFor="goo-rfnbo">RFNBO Mode</FieldLabel>
                  <Select
                    value={gooRfnboMode}
                    onValueChange={(v) => setGooRfnboMode(v as 'hourly' | 'monthly')}
                  >
                    <SelectTrigger id="goo-rfnbo">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="hourly">Hourly (2030+)</SelectItem>
                      <SelectItem value="monthly">Monthly (Transitional)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <div className="flex items-center gap-2 pb-1">
                  <Switch
                    id="goo-storage-toggle"
                    checked={gooEnableStorage}
                    onCheckedChange={setGooEnableStorage}
                  />
                  <FieldLabel htmlFor="goo-storage-toggle">BESS Shifting</FieldLabel>
                </div>

                <Button
                  type="button"
                  onClick={() => void runHourlyGoo()}
                  disabled={isGooBusy || !token}
                >
                  <RedoWorkbenchIcon className="size-3.5" aria-hidden="true" />
                  {isGooBusy ? 'Optimizing…' : 'Run 24/7 Matching'}
                </Button>
              </CardContent>
            </Card>

            {gooError && (
              <Alert
                variant="danger"
                action={
                  <Button type="button" size="sm" onClick={() => void runHourlyGoo()}>
                    Retry
                  </Button>
                }
              >
                <AlertTitle>24/7 GoO portfolio evaluation failed</AlertTitle>
                <AlertDescription>{gooError}</AlertDescription>
              </Alert>
            )}

            {gooResult && (
              <>
                <HydrationBanner hydration={gooResult.hydration} isSample={gooResult.is_sample} />

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="24/7 Hourly CFE (Shifted)"
                        value={fmtPct(gooResult.accounting.optimized_hourly_cfe_score * 100)}
                        delta={`+${gooResult.accounting.cfe_uplift_pp.toFixed(1)} pp`}
                        sublabel={`Unshifted baseline ${fmtPct(gooResult.accounting.baseline_hourly_cfe_score * 100)}`}
                        tone="success"
                        icon={<BoltWorkbenchIcon aria-hidden="true" />}
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="Monthly vs Annual Claim"
                        value={fmtPct(gooResult.accounting.monthly_matching_score * 100)}
                        sublabel={`Annual volumetric ${fmtPct(gooResult.accounting.annual_volumetric_score * 100)}`}
                        tone="blue"
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="Greenwashing Gap"
                        value={`${gooResult.accounting.hourly_vs_annual_greenwashing_gap_pp.toFixed(1)} pp`}
                        sublabel={`Post-BESS gap ${gooResult.accounting.post_storage_hourly_vs_annual_gap_pp.toFixed(1)} pp`}
                        tone="warning"
                        icon={<WarningWorkbenchIcon aria-hidden="true" />}
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="EU RFNBO Verdict"
                        value={gooResult.compliance.rfnbo_compliant ? 'Compliant' : 'Non-Compliant'}
                        sublabel={`Avoided ${fmtNum(gooResult.accounting.avoided_emissions_tco2, 2)} tCO₂e · Saved ${fmtEur(gooResult.economics.cost_savings_eur)}`}
                        tone={gooResult.compliance.rfnbo_compliant ? 'success' : 'danger'}
                      />
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        <Badge
                          variant={gooResult.compliance.rfnbo_compliant ? 'success' : 'danger'}
                          size="sm"
                        >
                          {gooResult.compliance.rfnbo_temporal_mode.toUpperCase()} RFNBO
                        </Badge>
                        {gooResult.compliance.rfnbo_non_compliance_reasons.map((reason) => (
                          <Badge key={reason} variant="warning" size="sm">
                            {reason.replace(/_/g, ' ')}
                          </Badge>
                        ))}
                      </div>
                    </CardContent>
                  </Card>
                </div>

                <ChartCard
                  title="Hourly Corporate Load vs Eligible Renewables & Storage Shift"
                  description={`Zone(s): ${gooResult.portfolio.load_zones.join(', ')} · Total load ${fmtNum(gooResult.portfolio.total_load_mwh, 1)} MWh · Storage discharged ${fmtNum(gooResult.storage_dispatch.total_discharged_mwh, 1)} MWh.`}
                >
                  <EChartsBase option={hourlyGooOption} height={350} loading={isGooBusy} />
                </ChartCard>

                <Card>
                  <CardHeader>
                    <CardTitle>Contracted Renewable Assets &amp; GoO Eligibility</CardTitle>
                    <CardDescription>
                      Additionality and bidding-zone correlation checks across all contracted generation
                      assets (all energy figures in MWh).
                    </CardDescription>
                  </CardHeader>
                  <CardContent>
                    <Table>
                      <TableHeader>
                        <TableRow>
                          <TableHead>Asset ID</TableHead>
                          <TableHead>Technology</TableHead>
                          <TableHead>Bidding Zone</TableHead>
                          <TableHead>Additional</TableHead>
                          <TableHead>Eligibility</TableHead>
                          <TableHead className="text-right">Generation (MWh)</TableHead>
                          <TableHead className="text-right">PPA Price (€/MWh)</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {gooResult.portfolio.assets.map((asset) => (
                          <TableRow key={asset.asset_id}>
                            <TableCell className="font-mono text-xs">{asset.asset_id}</TableCell>
                            <TableCell>{asset.technology.replace(/_/g, ' ')}</TableCell>
                            <TableCell>
                              <Badge variant="outline" size="sm">
                                {asset.bidding_zone}
                              </Badge>
                            </TableCell>
                            <TableCell>{asset.additional ? 'Yes' : 'No'}</TableCell>
                            <TableCell>
                              <Badge variant={asset.eligible ? 'success' : 'danger'} size="sm">
                                {asset.eligible
                                  ? 'Eligible'
                                  : asset.ineligibility_reason ?? 'Ineligible'}
                              </Badge>
                            </TableCell>
                            <TableCell className="text-right font-mono">
                              {fmtNum(asset.total_generation_mwh, 2)}
                            </TableCell>
                            <TableCell className="text-right font-mono">
                              {fmtEur(asset.ppa_price_eur_mwh, 1)}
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

          {/* ── TAB 3: PPA & TWO-WAY CFD HEDGE RISK ───────────────────────────── */}
          <TabsContent value="ppa-hedge" className="flex flex-col gap-5">
            <Card>
              <CardHeader>
                <CardTitle>EFET PPA &amp; EU EMD Two-Way CfD Controls</CardTitle>
                <CardDescription>
                  Quantify solar/wind cannibalization, negative-price streak exposure, bucket cashflow
                  variance reduction, VaR₉₅, and CVaR₉₅ uplift with exact cashflow reconciliation.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-wrap items-end gap-4">
                <Field className="min-w-60 flex-1">
                  <FieldLabel htmlFor="ppa-preset">Contract Structure (Sample)</FieldLabel>
                  <Select
                    value={ppaPreset}
                    onValueChange={(v) => {
                      setPpaPreset(v as PpaHedgePreset)
                      setPpaStrike('')
                      setPpaHedgeRatio('')
                    }}
                  >
                    <SelectTrigger id="ppa-preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {PPA_PRESETS.map((p) => (
                        <SelectItem key={p.value} value={p.value}>
                          {p.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <Field className="w-36">
                  <FieldLabel htmlFor="ppa-horizon">Horizon</FieldLabel>
                  <Select value={ppaHorizon} onValueChange={setPpaHorizon}>
                    <SelectTrigger id="ppa-horizon">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="168">168 h (7 days)</SelectItem>
                      <SelectItem value="336">336 h (14 days)</SelectItem>
                      <SelectItem value="720">720 h (30 days)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                {ppaPreset !== 'multi_contract_overlay' && (
                  <Field className="w-40">
                    <FieldLabel htmlFor="ppa-strike">Strike Override (€/MWh)</FieldLabel>
                    <Input
                      id="ppa-strike"
                      type="number"
                      step={1}
                      placeholder="Preset default"
                      value={ppaStrike}
                      onChange={(e) => setPpaStrike(e.target.value)}
                    />
                  </Field>
                )}

                {ppaPreset === 'pap_ppa' && (
                  <Field className="w-36">
                    <FieldLabel htmlFor="ppa-ratio">Hedge Ratio (0–1)</FieldLabel>
                    <Input
                      id="ppa-ratio"
                      type="number"
                      min={0}
                      max={1}
                      step={0.05}
                      placeholder="0.80"
                      value={ppaHedgeRatio}
                      onChange={(e) => setPpaHedgeRatio(e.target.value)}
                    />
                  </Field>
                )}

                <Button
                  type="button"
                  onClick={() => void runPpaHedge()}
                  disabled={isPpaBusy || !token}
                >
                  <RedoWorkbenchIcon className="size-3.5" aria-hidden="true" />
                  {isPpaBusy ? 'Settling…' : 'Run Hedge Risk'}
                </Button>
              </CardContent>
            </Card>

            {ppaError && (
              <Alert
                variant="danger"
                action={
                  <Button type="button" size="sm" onClick={() => void runPpaHedge()}>
                    Retry
                  </Button>
                }
              >
                <AlertTitle>PPA / CfD hedge evaluation failed</AlertTitle>
                <AlertDescription>{ppaError}</AlertDescription>
              </Alert>
            )}

            {ppaResult && (
              <>
                <HydrationBanner hydration={ppaResult.hydration} isSample={ppaResult.is_sample} />

                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="Hedged Revenue"
                        value={fmtEur(ppaResult.total_hedged_revenue_eur)}
                        delta={fmtSignedEur(ppaResult.total_hedge_settlement_eur)}
                        sublabel={`Merchant baseline ${fmtEur(ppaResult.total_merchant_revenue_eur)}`}
                        tone="brand"
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="Variance Reduction"
                        value={fmtPct(ppaResult.variance_reduction_pct)}
                        sublabel={`${ppaResult.n_buckets} buckets (${ppaResult.bucket_steps}h each)`}
                        tone={
                          (ppaResult.variance_reduction_pct ?? 0) > 0 ? 'success' : 'warning'
                        }
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="VaR₉₅ Uplift (Bucket)"
                        value={fmtSignedEur(ppaResult.var95_uplift_eur)}
                        sublabel={`Hedged ${fmtEur(ppaResult.hedged_var95_eur)} vs Merchant ${fmtEur(ppaResult.merchant_var95_eur)}`}
                        tone={ppaResult.var95_uplift_eur >= 0 ? 'success' : 'warning'}
                      />
                    </CardContent>
                  </Card>

                  <Card>
                    <CardContent className="pt-5">
                      <CardStat
                        label="CVaR₉₅ Uplift (Tail)"
                        value={fmtSignedEur(ppaResult.cvar95_uplift_eur)}
                        sublabel={`Hedged ${fmtEur(ppaResult.hedged_cvar95_eur)} vs Merchant ${fmtEur(ppaResult.merchant_cvar95_eur)}`}
                        tone={ppaResult.cvar95_uplift_eur >= 0 ? 'success' : 'warning'}
                      />
                      <div className="mt-2">
                        <Badge
                          variant={ppaResult.cashflow_reconciled ? 'success' : 'danger'}
                          size="sm"
                          icon={<CheckWorkbenchIcon className="size-3" aria-hidden="true" />}
                        >
                          {ppaResult.cashflow_reconciled
                            ? 'Cashflow reconciled'
                            : 'Reconciliation mismatch'}
                        </Badge>
                      </div>
                    </CardContent>
                  </Card>
                </div>

                <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
                  <div className="lg:col-span-2">
                    <ChartCard
                      title="Merchant Baseline vs Hedged Bucket Cashflows"
                      description="Daily aggregated cashflow comparison illustrating downside protection and volatility compression."
                    >
                      <EChartsBase option={ppaBucketOption} height={340} loading={isPpaBusy} />
                    </ChartCard>
                  </div>

                  <Card>
                    <CardHeader>
                      <CardTitle>Renewable Capture &amp; Negative-Price Exposure</CardTitle>
                      <CardDescription>
                        Cannibalization discount and consecutive negative-price streak diagnostics.
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="flex flex-col gap-3">
                      <div className="flex items-center justify-between border-b border-(--border-subtle) pb-2 text-sm">
                        <Text as="span" tone="soft">
                          Total Generation
                        </Text>
                        <Text as="span" mono weight="semibold">
                          {fmtNum(ppaResult.capture_metrics.total_generation_mwh, 1)} MWh
                        </Text>
                      </div>
                      <div className="flex items-center justify-between border-b border-(--border-subtle) pb-2 text-sm">
                        <Text as="span" tone="soft">
                          Baseload Spot Average
                        </Text>
                        <Text as="span" mono weight="semibold">
                          {fmtEur(ppaResult.capture_metrics.baseload_price_eur_per_mwh, 1)}/MWh
                        </Text>
                      </div>
                      <div className="flex items-center justify-between border-b border-(--border-subtle) pb-2 text-sm">
                        <Text as="span" tone="soft">
                          Capture Price
                        </Text>
                        <Text as="span" mono weight="semibold">
                          {fmtEur(ppaResult.capture_metrics.capture_price_eur_per_mwh, 1)}/MWh
                        </Text>
                      </div>
                      <div className="flex items-center justify-between border-b border-(--border-subtle) pb-2 text-sm">
                        <Text as="span" tone="soft">
                          Capture Rate
                        </Text>
                        <Text as="span" mono weight="semibold">
                          {ppaResult.capture_metrics.capture_rate !== null
                            ? fmtPct(ppaResult.capture_metrics.capture_rate * 100)
                            : '—'}
                        </Text>
                      </div>
                      <div className="flex items-center justify-between border-b border-(--border-subtle) pb-2 text-sm">
                        <Text as="span" tone="soft">
                          Cannibalization Discount
                        </Text>
                        <Text as="span" mono weight="semibold">
                          {fmtEur(
                            ppaResult.capture_metrics.cannibalization_discount_eur_per_mwh,
                            1,
                          )}
                          /MWh
                        </Text>
                      </div>
                      <div className="flex items-center justify-between border-b border-(--border-subtle) pb-2 text-sm">
                        <Text as="span" tone="soft">
                          Negative-Price Hours
                        </Text>
                        <Badge
                          variant={
                            ppaResult.capture_metrics.negative_price_hours > 0
                              ? 'warning'
                              : 'success'
                          }
                          size="sm"
                        >
                          {fmtNum(ppaResult.capture_metrics.negative_price_hours, 0)} h (max streak{' '}
                          {fmtNum(ppaResult.capture_metrics.max_negative_streak_hours, 0)} h)
                        </Badge>
                      </div>
                      <div className="flex items-center justify-between text-sm">
                        <Text as="span" tone="soft">
                          Suspended Output
                        </Text>
                        <Text as="span" mono weight="semibold">
                          {fmtNum(ppaResult.capture_metrics.suspended_generation_mwh, 1)} MWh
                        </Text>
                      </div>
                    </CardContent>
                  </Card>
                </div>
              </>
            )}
          </TabsContent>
        </Tabs>
      </div>
    </DashboardPageShell>
  )
}
