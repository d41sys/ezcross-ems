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
} from '@/components/ui'
import {
  evaluateDistrictLecEnergySharing,
  evaluateDistrictMicrogridResilience,
  evaluateDistrictProjectFinance,
  getEnvironments,
  type AllocationKeyType,
  type DistrictDataSource,
  type Environment,
  type LecEnergySharingStudyResponse,
  type LecMemberProfileInput,
  type MicrogridResilienceStudyRequest,
  type MicrogridResilienceStudyResponse,
  type ProjectFinanceStudyResponse,
} from '@/lib/api'

// ─── Labelled sample presets (explicitly marked in UI and API payload) ───────

interface FinanceFormState {
  capexEur: string
  annualOpexEur: string
  lifetimeYears: string
  discountRatePct: string
  energySavingsEur: string
  faasRevenueEur: string
  degradationPct: string
  escalationPct: string
  includeDebt: boolean
  debtRatioPct: string
  interestRatePct: string
  tenorYears: string
  minDscrCovenant: string
  annualEnergyKwh: string
}

const SAMPLE_FINANCE_FORM: FinanceFormState = {
  capexEur: '480000',
  annualOpexEur: '14000',
  lifetimeYears: '15',
  discountRatePct: '6',
  energySavingsEur: '54000',
  faasRevenueEur: '22000',
  degradationPct: '0.5',
  escalationPct: '2.0',
  includeDebt: true,
  debtRatioPct: '65',
  interestRatePct: '4.5',
  tenorYears: '10',
  minDscrCovenant: '1.2',
  annualEnergyKwh: '520000',
}

interface ResilienceFormState {
  vollEurPerKwh: string
  bessCapacityKwh: string
  bessPowerKw: string
  bessInitialSocPct: string
  generatorRatedKw: string
  generatorFuelKwh: string
  sweepWindowHours: string
  useDbAssetsWhenSelected: boolean
}

const SAMPLE_RESILIENCE_FORM: ResilienceFormState = {
  vollEurPerKwh: '12',
  bessCapacityKwh: '320',
  bessPowerKw: '120',
  bessInitialSocPct: '75',
  generatorRatedKw: '90',
  generatorFuelKwh: '650',
  sweepWindowHours: '6',
  useDbAssetsWhenSelected: true,
}

const SAMPLE_OUTAGE_CRITICAL_LOAD_KW = [
  42, 40, 38, 40, 45, 55, 68, 76, 80, 74, 68, 64,
  62, 65, 70, 78, 84, 82, 74, 66, 58, 52, 46, 44,
]

const SAMPLE_OUTAGE_PV_KW = [
  0, 0, 0, 0, 0, 4, 18, 42, 68, 92, 108, 118,
  120, 112, 95, 72, 44, 18, 4, 0, 0, 0, 0, 0,
]

interface LecFormState {
  keyType: AllocationKeyType
  retailPriceEur: string
  feedInTariffEur: string
  gridFeeDiscountEur: string
  includeShapley: boolean
  hydrateFromDbBuildings: boolean
}

const SAMPLE_LEC_FORM: LecFormState = {
  keyType: 'dynamic_proportional',
  retailPriceEur: '0.30',
  feedInTariffEur: '0.08',
  gridFeeDiscountEur: '0.025',
  includeShapley: true,
  hydrateFromDbBuildings: false,
}

const SAMPLE_LEC_MEMBERS: LecMemberProfileInput[] = [
  {
    member_id: 'residential-block-a',
    demand_kwh: [8, 7, 6, 7, 10, 14, 16, 12, 9, 8, 8, 10, 11, 10, 12, 16, 20, 22, 19, 15, 12, 10, 9, 8],
    generation_kwh: [0, 0, 0, 0, 0, 2, 10, 22, 34, 44, 50, 52, 50, 46, 38, 26, 14, 4, 0, 0, 0, 0, 0, 0],
    static_share: 0.25,
    priority_tier: 1,
  },
  {
    member_id: 'campus-office-b',
    demand_kwh: [4, 4, 4, 5, 8, 16, 28, 36, 42, 44, 42, 40, 38, 40, 38, 30, 18, 10, 6, 5, 4, 4, 4, 4],
    generation_kwh: [0, 0, 0, 0, 0, 1, 4, 10, 14, 18, 20, 20, 18, 16, 12, 8, 4, 1, 0, 0, 0, 0, 0, 0],
    static_share: 0.3,
    priority_tier: 2,
  },
  {
    member_id: 'primary-school-c',
    demand_kwh: [3, 3, 3, 3, 5, 10, 22, 30, 32, 30, 28, 26, 24, 22, 16, 8, 5, 4, 3, 3, 3, 3, 3, 3],
    generation_kwh: [0, 0, 0, 0, 0, 2, 8, 16, 24, 30, 34, 36, 34, 30, 24, 16, 8, 2, 0, 0, 0, 0, 0, 0],
    static_share: 0.25,
    priority_tier: 1,
  },
  {
    member_id: 'health-clinic-d',
    demand_kwh: [10, 10, 10, 11, 14, 18, 24, 26, 28, 28, 26, 26, 26, 26, 25, 24, 22, 18, 16, 14, 12, 11, 10, 10],
    generation_kwh: [0, 0, 0, 0, 0, 0, 2, 5, 8, 10, 12, 12, 11, 10, 8, 5, 2, 0, 0, 0, 0, 0, 0, 0],
    static_share: 0.2,
    priority_tier: 0,
  },
]

const SAMPLE_LEC_COMMUNITY_PV_KWH = [
  0, 0, 0, 0, 0, 3, 12, 24, 38, 48, 54, 58,
  56, 50, 42, 30, 16, 5, 0, 0, 0, 0, 0, 0,
]

// ─── Formatting helpers ──────────────────────────────────────────────────────

function formatEur(value: number | null | undefined, digits = 0): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return new Intl.NumberFormat('en-IE', {
    style: 'currency',
    currency: 'EUR',
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(value)
}

function formatSignedEur(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${formatEur(value)}`
}

function formatNumber(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return new Intl.NumberFormat('en-IE', {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  }).format(value)
}

function formatPct(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${formatNumber(value, digits)}%`
}

function dataSourceBadgeMeta(source: DistrictDataSource): {
  label: string
  variant: 'success' | 'info' | 'warning' | 'neutral'
} {
  switch (source) {
    case 'database_environment':
      return { label: 'Database environment', variant: 'success' }
    case 'database_environment_with_user_inputs':
      return { label: 'DB environment + study inputs', variant: 'info' }
    case 'sample_preset':
      return { label: 'Sample scenario (labelled)', variant: 'warning' }
    default:
      return { label: 'User-supplied inputs', variant: 'neutral' }
  }
}

function verdictBadgeVariant(
  verdict: 'RESILIENT' | 'PARTIAL' | 'AT_RISK',
): 'success' | 'warning' | 'danger' {
  if (verdict === 'RESILIENT') return 'success'
  if (verdict === 'PARTIAL') return 'warning'
  return 'danger'
}

const TORNADO_DRIVER_LABELS: Record<string, string> = {
  capex_eur: 'CAPEX (EUR)',
  discount_rate: 'Discount rate',
  annual_revenue_eur: 'Annual revenue',
  annual_opex_eur: 'Annual OPEX',
  degradation_rate: 'Degradation rate',
}

function parseFinite(raw: string, fallback: number): number {
  const num = Number(raw)
  return Number.isFinite(num) ? num : fallback
}

// ─── Main Workbench ──────────────────────────────────────────────────────────

export function DistrictPlanningWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken

  const [activeTab, setActiveTab] = useState<'finance' | 'resilience' | 'lec'>('finance')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [envLoadError, setEnvLoadError] = useState<string | null>(null)

  // Tab 1: Project Finance state
  const [financeForm, setFinanceForm] = useState<FinanceFormState>(SAMPLE_FINANCE_FORM)
  const [financeIsSample, setFinanceIsSample] = useState<boolean>(true)
  const [financeLoading, setFinanceLoading] = useState<boolean>(false)
  const [financeError, setFinanceError] = useState<string | null>(null)
  const [financeResult, setFinanceResult] = useState<ProjectFinanceStudyResponse | null>(null)

  // Tab 2: Microgrid Resilience state
  const [resilienceForm, setResilienceForm] = useState<ResilienceFormState>(SAMPLE_RESILIENCE_FORM)
  const [resilienceIsSample, setResilienceIsSample] = useState<boolean>(true)
  const [resilienceLoading, setResilienceLoading] = useState<boolean>(false)
  const [resilienceError, setResilienceError] = useState<string | null>(null)
  const [resilienceResult, setResilienceResult] = useState<MicrogridResilienceStudyResponse | null>(null)

  // Tab 3: LEC Energy Sharing state
  const [lecForm, setLecForm] = useState<LecFormState>(SAMPLE_LEC_FORM)
  const [lecIsSample, setLecIsSample] = useState<boolean>(true)
  const [lecLoading, setLecLoading] = useState<boolean>(false)
  const [lecError, setLecError] = useState<string | null>(null)
  const [lecResult, setLecResult] = useState<LecEnergySharingStudyResponse | null>(null)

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
          setEnvLoadError(err instanceof Error ? err.message : 'Unable to load environments')
        }
      })
    return () => {
      cancelled = true
    }
  }, [token])

  const parsedEnvId = selectedEnvId === 'none' ? null : Number(selectedEnvId)

  // ── Handlers ───────────────────────────────────────────────────────────────

  async function executeProjectFinance(useSampleFlag?: boolean) {
    if (!token) {
      setFinanceError('Sign in to evaluate project finance studies.')
      return
    }
    setFinanceLoading(true)
    setFinanceError(null)
    try {
      const lifetime = Math.max(1, Math.min(50, Math.round(parseFinite(financeForm.lifetimeYears, 15))))
      const tenor = Math.max(1, Math.min(lifetime, Math.round(parseFinite(financeForm.tenorYears, 10))))
      const annualEnergy = parseFinite(financeForm.annualEnergyKwh, 0)
      const isSample = useSampleFlag ?? financeIsSample

      const response = await evaluateDistrictProjectFinance(token, {
        environment_id: parsedEnvId,
        is_sample_preset: parsedEnvId === null && isSample,
        capex_eur: Math.max(0, parseFinite(financeForm.capexEur, 480000)),
        annual_opex_eur: Math.max(0, parseFinite(financeForm.annualOpexEur, 14000)),
        lifetime_years: lifetime,
        discount_rate: parseFinite(financeForm.discountRatePct, 6) / 100,
        energy_savings_eur: parseFinite(financeForm.energySavingsEur, 54000),
        faas_revenue_eur: parseFinite(financeForm.faasRevenueEur, 22000),
        degradation_rate: Math.max(0, Math.min(0.99, parseFinite(financeForm.degradationPct, 0.5) / 100)),
        escalation_rate: parseFinite(financeForm.escalationPct, 2.0) / 100,
        debt_ratio: financeForm.includeDebt
          ? Math.max(0, Math.min(1, parseFinite(financeForm.debtRatioPct, 65) / 100))
          : null,
        interest_rate: financeForm.includeDebt
          ? Math.max(0, parseFinite(financeForm.interestRatePct, 4.5) / 100)
          : null,
        tenor_years: financeForm.includeDebt ? tenor : null,
        min_dscr_covenant: Math.max(0.1, parseFinite(financeForm.minDscrCovenant, 1.2)),
        annual_energy_kwh: annualEnergy > 0 ? annualEnergy : null,
      })
      setFinanceResult(response)
    } catch (err: unknown) {
      setFinanceError(err instanceof Error ? err.message : 'Project finance evaluation failed')
    } finally {
      setFinanceLoading(false)
    }
  }

  async function runMicrogridResilience(useSampleFlag?: boolean) {
    if (!token) {
      setResilienceError('Sign in to evaluate microgrid outage resilience.')
      return
    }
    setResilienceLoading(true)
    setResilienceError(null)
    try {
      const isSample = useSampleFlag ?? resilienceIsSample
      const hydrateFromDb = parsedEnvId !== null && resilienceForm.useDbAssetsWhenSelected
      const bessCap = Math.max(0, parseFinite(resilienceForm.bessCapacityKwh, 320))
      const bessKw = Math.max(0, parseFinite(resilienceForm.bessPowerKw, 120))
      const bessInitSoc = Math.max(0, Math.min(1, parseFinite(resilienceForm.bessInitialSocPct, 75) / 100))
      const genKw = Math.max(0, parseFinite(resilienceForm.generatorRatedKw, 90))
      const genFuel = Math.max(0, parseFinite(resilienceForm.generatorFuelKwh, 650))
      const voll = Math.max(0, parseFinite(resilienceForm.vollEurPerKwh, 12))
      const sweepHours = Math.max(1, Math.min(24, Math.round(parseFinite(resilienceForm.sweepWindowHours, 6))))

      const payload: MicrogridResilienceStudyRequest = {
        environment_id: parsedEnvId,
        is_sample_preset: parsedEnvId === null && isSample,
        outage: {
          critical_load_kw: SAMPLE_OUTAGE_CRITICAL_LOAD_KW,
          pv_available_kw: SAMPLE_OUTAGE_PV_KW,
          include_timeseries: true,
        },
        sweep: {
          critical_load_kw: SAMPLE_OUTAGE_CRITICAL_LOAD_KW,
          pv_available_kw: SAMPLE_OUTAGE_PV_KW,
          outage_duration_hours: sweepHours,
          stride: 1,
          wrap_around: true,
        },
        voll_eur_per_kwh: voll,
        dt_hours: 1.0,
      }

      if (!hydrateFromDb) {
        payload.bess =
          bessCap > 0
            ? {
                capacity_kwh: bessCap,
                initial_soc: bessInitSoc,
                min_soc: 0.1,
                max_soc: 0.95,
                max_charge_kw: bessKw,
                max_discharge_kw: bessKw,
                charge_efficiency: 0.95,
                discharge_efficiency: 0.95,
              }
            : null
        payload.generator =
          genKw > 0
            ? {
                rated_kw: genKw,
                min_load_kw: Math.min(genKw, 15),
                fuel_reserve_kwh_e: genFuel > 0 ? genFuel : null,
              }
            : null
        payload.reserve = {
          assets: [
            ...(bessKw > 0
              ? [{ asset_id: 'district-bess-1', kind: 'bess' as const, available_kw: bessKw, grid_forming: true }]
              : []),
            ...(genKw > 0
              ? [{ asset_id: 'district-chp-1', kind: 'chp' as const, available_kw: genKw, grid_forming: true }]
              : []),
            { asset_id: 'district-pv-array', kind: 'pv' as const, available_kw: 120, grid_forming: false },
          ],
          critical_load_kw: Math.max(...SAMPLE_OUTAGE_CRITICAL_LOAD_KW),
          pv_cloud_ramp_drop_kw: 20,
          min_spinning_reserve_pct: 10,
          min_grid_forming_units: 1,
        }
      }

      const response = await evaluateDistrictMicrogridResilience(token, payload)
      setResilienceResult(response)
    } catch (err: unknown) {
      setResilienceError(err instanceof Error ? err.message : 'Microgrid resilience evaluation failed')
    } finally {
      setResilienceLoading(false)
    }
  }

  async function runLecEnergySharing(useSampleFlag?: boolean) {
    if (!token) {
      setLecError('Sign in to evaluate EU RED II/III LEC energy sharing.')
      return
    }
    setLecLoading(true)
    setLecError(null)
    try {
      const isSample = useSampleFlag ?? lecIsSample
      const hydrateFromDb = parsedEnvId !== null && lecForm.hydrateFromDbBuildings

      const response = await evaluateDistrictLecEnergySharing(token, {
        environment_id: parsedEnvId,
        is_sample_preset: parsedEnvId === null && isSample,
        members: hydrateFromDb ? null : SAMPLE_LEC_MEMBERS,
        community_generation_kwh: hydrateFromDb ? null : SAMPLE_LEC_COMMUNITY_PV_KWH,
        key_type: lecForm.keyType,
        retail_import_eur_per_kwh: Math.max(0, parseFinite(lecForm.retailPriceEur, 0.3)),
        feed_in_eur_per_kwh: Math.max(0, parseFinite(lecForm.feedInTariffEur, 0.08)),
        local_grid_fee_discount_eur_per_kwh: Math.max(0, parseFinite(lecForm.gridFeeDiscountEur, 0.025)),
        include_shapley: lecForm.includeShapley,
      })
      setLecResult(response)
    } catch (err: unknown) {
      setLecError(err instanceof Error ? err.message : 'LEC energy-sharing evaluation failed')
    } finally {
      setLecLoading(false)
    }
  }

  // ── ECharts Options ────────────────────────────────────────────────────────

  const cashflowDscrOption = useMemo<EChartsOption>(() => {
    if (!financeResult) return {}
    const cumDisc = financeResult.valuation.cumulative_discounted_cashflows_eur
    const years = cumDisc.map((_, idx) => `Y${idx}`)
    const dscrMap = new Map<number, number | null>()
    for (const row of financeResult.debt?.schedule ?? []) {
      dscrMap.set(row.year, row.dscr)
    }
    const dscrSeries = cumDisc.map((_, idx) => (idx === 0 ? null : (dscrMap.get(idx) ?? null)))
    const covenant = financeResult.debt?.min_dscr_covenant ?? null

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 68, right: 56, top: 24, bottom: 44 },
      xAxis: { type: 'category', data: years },
      yAxis: [
        {
          type: 'value',
          name: 'EUR',
          axisLabel: { formatter: (val: number) => `${Math.round(val / 1000)}k` },
        },
        {
          type: 'value',
          name: 'DSCR (x)',
          min: 0,
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Cumulative discounted CF',
          type: 'line',
          yAxisIndex: 0,
          smooth: true,
          areaStyle: { opacity: 0.14 },
          data: cumDisc.map((v) => Number(v.toFixed(0))),
        },
        ...(financeResult.debt
          ? [
              {
                name: 'Annual DSCR',
                type: 'bar' as const,
                yAxisIndex: 1,
                barMaxWidth: 20,
                data: dscrSeries.map((v) => (v == null ? null : Number(v.toFixed(2)))),
                markLine:
                  covenant != null
                    ? {
                        silent: true,
                        symbol: 'none',
                        data: [{ yAxis: covenant, name: `Covenant ${covenant.toFixed(2)}x` }],
                      }
                    : undefined,
              },
            ]
          : []),
      ],
    }
  }, [financeResult])

  const tornadoOption = useMemo<EChartsOption>(() => {
    if (!financeResult) return {}
    const rows = [...financeResult.lcoe_and_sensitivity.tornado].reverse()
    const categories = rows.map((row) => TORNADO_DRIVER_LABELS[row.driver] ?? row.driver)
    const lowDeltas = rows.map((row) => Number((row.low_npv - row.base_npv).toFixed(0)))
    const highDeltas = rows.map((row) => Number((row.high_npv - row.base_npv).toFixed(0)))

    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
      },
      legend: { bottom: 0 },
      grid: { left: 132, right: 28, top: 18, bottom: 44 },
      xAxis: {
        type: 'value',
        name: 'NPV delta (EUR)',
        axisLabel: { formatter: (val: number) => `${Math.round(val / 1000)}k` },
      },
      yAxis: { type: 'category', data: categories },
      series: [
        {
          name: `-${financeResult.lcoe_and_sensitivity.swing_pct}% driver`,
          type: 'bar',
          data: lowDeltas,
          barMaxWidth: 18,
        },
        {
          name: `+${financeResult.lcoe_and_sensitivity.swing_pct}% driver`,
          type: 'bar',
          data: highDeltas,
          barMaxWidth: 18,
        },
      ],
    }
  }, [financeResult])

  const outageDispatchOption = useMemo<EChartsOption>(() => {
    if (!resilienceResult?.dispatch_trace) return {}
    const trace = resilienceResult.dispatch_trace
    const hours = trace.critical_load_kw.map((_, idx) => `H${idx + 1}`)

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 56, right: 56, top: 24, bottom: 48 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'Power (kW)' },
        { type: 'value', name: 'SoC (%)', min: 0, max: 100, splitLine: { show: false } },
      ],
      series: [
        {
          name: 'PV to load',
          type: 'bar',
          stack: 'supply',
          data: trace.pv_to_load_kw.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'BESS discharge',
          type: 'bar',
          stack: 'supply',
          data: trace.bess_discharge_kw.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Generator / CHP',
          type: 'bar',
          stack: 'supply',
          data: trace.generator_to_load_kw.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Unserved load',
          type: 'bar',
          stack: 'supply',
          data: trace.unserved_kw.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Critical load',
          type: 'line',
          smooth: false,
          symbol: 'circle',
          symbolSize: 5,
          data: trace.critical_load_kw.map((v) => Number(v.toFixed(1))),
        },
        ...(trace.soc_trace && trace.soc_trace.length > 0
          ? [
              {
                name: 'BESS SoC',
                type: 'line' as const,
                yAxisIndex: 1,
                smooth: true,
                lineStyle: { type: 'dashed' as const },
                data: trace.soc_trace.map((v) => Number((v * 100).toFixed(1))),
              },
            ]
          : []),
      ],
    }
  }, [resilienceResult])

  const lecComparisonOption = useMemo<EChartsOption>(() => {
    if (!lecResult) return {}
    const members = lecResult.settlement.members
    const labels = members.map((m) => m.member_id)
    const shapleyMap = lecResult.shapley?.shapley_values_eur ?? {}

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0 },
      grid: { left: 60, right: 24, top: 24, bottom: 48 },
      xAxis: { type: 'category', data: labels },
      yAxis: { type: 'value', name: 'EUR' },
      series: [
        {
          name: 'Standalone bill (baseline)',
          type: 'bar',
          data: members.map((m) => Number(m.standalone_bill_eur.toFixed(2))),
        },
        {
          name: 'Community bill',
          type: 'bar',
          data: members.map((m) => Number(m.community_bill_eur.toFixed(2))),
        },
        {
          name: 'Member savings',
          type: 'bar',
          data: members.map((m) => Number(m.savings_eur.toFixed(2))),
        },
        ...(lecResult.shapley
          ? [
              {
                name: 'Shapley fair savings',
                type: 'bar' as const,
                data: members.map((m) => Number((shapleyMap[m.member_id] ?? 0).toFixed(2))),
              },
            ]
          : []),
      ],
    }
  }, [lecResult])

  // ── Render ─────────────────────────────────────────────────────────────────

  return (
    <DashboardPageShell>
      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as 'finance' | 'resilience' | 'lec')}
        className="flex flex-col gap-3"
      >
        <section
          data-slot="page-header-card"
          className="rounded-xl border border-(--border-default) bg-(--surface-bg) px-4 py-3.5 shadow-none"
        >
          <PageHeader
            size="sm"
            title="District planning"
            description="Evaluate project bankability, microgrid outage resilience, and local energy community sharing."
            actions={
              <div className="flex flex-wrap items-center gap-2">
                <div className="w-64">
                  <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                    <SelectTrigger aria-label="Link database environment">
                      <SelectValue placeholder="Select database environment" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="none">Direct inputs (no linked site)</SelectItem>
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
          <div className="mt-3 border-t border-(--border-subtle) pt-2.5">
            <TabsList>
              <TabsTrigger value="finance">Project Finance &amp; Bankability</TabsTrigger>
              <TabsTrigger value="resilience">Microgrid Outage Resilience</TabsTrigger>
              <TabsTrigger value="lec">EU RED II/III LEC Sharing</TabsTrigger>
            </TabsList>
          </div>
        </section>

        {envLoadError && (
          <Alert variant="warning">
            <AlertTitle>Environment list unavailable</AlertTitle>
            <AlertDescription>{envLoadError}</AlertDescription>
          </Alert>
        )}

        {/* ── TAB 1: PROJECT FINANCE & BANKABILITY ────────────────────────── */}
        <TabsContent value="finance" className="mt-0 flex flex-col gap-3">
          <Card>
            <CardHeader
              action={
                <div className="flex flex-wrap items-center gap-2">
                  {financeResult && (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => {
                        setFinanceForm(SAMPLE_FINANCE_FORM)
                        setFinanceIsSample(true)
                        void executeProjectFinance(true)
                      }}
                      disabled={financeLoading}
                    >
                      Run labelled sample
                    </Button>
                  )}
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void executeProjectFinance()}
                    disabled={financeLoading}
                  >
                    {financeLoading ? 'Evaluating…' : 'Evaluate bankability'}
                  </Button>
                </div>
              }
            >
              <CardTitle>District Investment &amp; FaaS Revenue Streams</CardTitle>
              <CardDescription>
                Separates avoided retail energy cost from FaaS market revenue and compares directly against the no-FaaS baseline (target payback reduction ≤ −10%).
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel htmlFor="pf-capex">CAPEX (EUR)</FieldLabel>
                  <Input
                    id="pf-capex"
                    type="number"
                    value={financeForm.capexEur}
                    onChange={(e) => {
                      setFinanceIsSample(false)
                      setFinanceForm((prev) => ({ ...prev, capexEur: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="pf-opex">Annual OPEX (EUR/yr)</FieldLabel>
                  <Input
                    id="pf-opex"
                    type="number"
                    value={financeForm.annualOpexEur}
                    onChange={(e) => {
                      setFinanceIsSample(false)
                      setFinanceForm((prev) => ({ ...prev, annualOpexEur: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="pf-savings">Energy savings (avoided cost EUR/yr)</FieldLabel>
                  <Input
                    id="pf-savings"
                    type="number"
                    value={financeForm.energySavingsEur}
                    onChange={(e) => {
                      setFinanceIsSample(false)
                      setFinanceForm((prev) => ({ ...prev, energySavingsEur: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="pf-faas">FaaS market revenue (EUR/yr)</FieldLabel>
                  <Input
                    id="pf-faas"
                    type="number"
                    value={financeForm.faasRevenueEur}
                    onChange={(e) => {
                      setFinanceIsSample(false)
                      setFinanceForm((prev) => ({ ...prev, faasRevenueEur: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="pf-lifetime">Economic lifetime (yr)</FieldLabel>
                  <Input
                    id="pf-lifetime"
                    type="number"
                    value={financeForm.lifetimeYears}
                    onChange={(e) => {
                      setFinanceIsSample(false)
                      setFinanceForm((prev) => ({ ...prev, lifetimeYears: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="pf-discount">Discount rate (%)</FieldLabel>
                  <Input
                    id="pf-discount"
                    type="number"
                    step="0.1"
                    value={financeForm.discountRatePct}
                    onChange={(e) => {
                      setFinanceIsSample(false)
                      setFinanceForm((prev) => ({ ...prev, discountRatePct: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="pf-energy">Annual energy output (kWh/yr, LCOE)</FieldLabel>
                  <Input
                    id="pf-energy"
                    type="number"
                    value={financeForm.annualEnergyKwh}
                    onChange={(e) => {
                      setFinanceIsSample(false)
                      setFinanceForm((prev) => ({ ...prev, annualEnergyKwh: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="pf-debt-toggle">Project debt &amp; DSCR sizing</FieldLabel>
                  <div className="flex h-9 items-center gap-2">
                    <Switch
                      id="pf-debt-toggle"
                      checked={financeForm.includeDebt}
                      onCheckedChange={(checked) => {
                        setFinanceIsSample(false)
                        setFinanceForm((prev) => ({ ...prev, includeDebt: checked }))
                      }}
                    />
                    <Text size="xs" tone="soft">
                      {financeForm.includeDebt ? 'Debt enabled' : 'All-equity'}
                    </Text>
                  </div>
                </Field>
              </div>

              {financeForm.includeDebt && (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <Field>
                    <FieldLabel htmlFor="pf-debt-ratio">Debt ratio (%)</FieldLabel>
                    <Input
                      id="pf-debt-ratio"
                      type="number"
                      value={financeForm.debtRatioPct}
                      onChange={(e) => {
                        setFinanceIsSample(false)
                        setFinanceForm((prev) => ({ ...prev, debtRatioPct: e.target.value }))
                      }}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="pf-interest">Loan interest rate (%)</FieldLabel>
                    <Input
                      id="pf-interest"
                      type="number"
                      step="0.1"
                      value={financeForm.interestRatePct}
                      onChange={(e) => {
                        setFinanceIsSample(false)
                        setFinanceForm((prev) => ({ ...prev, interestRatePct: e.target.value }))
                      }}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="pf-tenor">Tenor (years)</FieldLabel>
                    <Input
                      id="pf-tenor"
                      type="number"
                      value={financeForm.tenorYears}
                      onChange={(e) => {
                        setFinanceIsSample(false)
                        setFinanceForm((prev) => ({ ...prev, tenorYears: e.target.value }))
                      }}
                    />
                  </Field>
                  <Field>
                    <FieldLabel htmlFor="pf-covenant">Min DSCR covenant (x)</FieldLabel>
                    <Input
                      id="pf-covenant"
                      type="number"
                      step="0.05"
                      value={financeForm.minDscrCovenant}
                      onChange={(e) => {
                        setFinanceIsSample(false)
                        setFinanceForm((prev) => ({ ...prev, minDscrCovenant: e.target.value }))
                      }}
                    />
                  </Field>
                </div>
              )}
            </CardContent>
          </Card>

          {financeError && (
            <Alert variant="danger">
              <AlertTitle>Project finance study failed</AlertTitle>
              <AlertDescription>{financeError}</AlertDescription>
            </Alert>
          )}

          {!financeResult ? (
            <EmptyState
              variant="dashed"
              title="No bankability evaluation yet"
              description="Run the labelled sample district scenario or enter your site CAPEX/OPEX and FaaS revenue streams."
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    setFinanceForm(SAMPLE_FINANCE_FORM)
                    setFinanceIsSample(true)
                    void executeProjectFinance(true)
                  }}
                >
                  Run labelled sample
                </Button>
              }
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={dataSourceBadgeMeta(financeResult.data_source).variant}>
                  {dataSourceBadgeMeta(financeResult.data_source).label}
                </Badge>
                <Badge variant={financeResult.revenue_streams.streams_separated ? 'success' : 'warning'}>
                  {financeResult.revenue_streams.streams_separated
                    ? 'Energy vs FaaS streams separated'
                    : 'Bundled revenue'}
                </Badge>
                <Badge variant={financeResult.reconciliation.all_checks_passed ? 'success' : 'danger'}>
                  {financeResult.reconciliation.all_checks_passed
                    ? 'Reconciliation passed'
                    : 'Reconciliation check failed'}
                </Badge>
                {financeResult.debt && (
                  <Badge variant={financeResult.debt.bankable ? 'success' : 'danger'}>
                    {financeResult.debt.bankable
                      ? `Bankable (min DSCR ${formatNumber(financeResult.debt.min_dscr, 2)}x)`
                      : `Below covenant (min DSCR ${formatNumber(financeResult.debt.min_dscr, 2)}x)`}
                  </Badge>
                )}
                {financeResult.baseline_delta.o1_payback_target_met !== null && (
                  <Badge variant={financeResult.baseline_delta.o1_payback_target_met ? 'success' : 'neutral'}>
                    {financeResult.baseline_delta.o1_payback_target_met
                      ? 'O1 payback target met (≤ −10%)'
                      : 'O1 payback target not met'}
                  </Badge>
                )}
              </div>

              {financeResult.hydration_notes.length > 0 && (
                <Alert variant="info">
                  <AlertTitle>Data provenance &amp; hydration notes</AlertTitle>
                  <AlertDescription>{financeResult.hydration_notes.join(' ')}</AlertDescription>
                </Alert>
              )}

              {/* Baseline-delta first KPI row */}
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card className="p-4">
                  <CardStat
                    label="NPV delta vs no-FaaS baseline"
                    value={formatSignedEur(financeResult.baseline_delta.npv_delta_eur)}
                    sublabel={`Project NPV: ${formatEur(financeResult.valuation.npv_eur)} (baseline ${formatEur(financeResult.baseline_delta.baseline_npv_eur)})`}
                    tone={financeResult.baseline_delta.npv_delta_eur >= 0 ? 'success' : 'danger'}
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Simple payback delta (O1)"
                    value={
                      financeResult.baseline_delta.payback_delta_pct != null
                        ? `${financeResult.baseline_delta.payback_delta_pct > 0 ? '+' : ''}${formatNumber(financeResult.baseline_delta.payback_delta_pct, 1)}%`
                        : '—'
                    }
                    sublabel={`Payback: ${formatNumber(financeResult.valuation.simple_payback_years, 2)} yr vs ${formatNumber(financeResult.baseline_delta.baseline_simple_payback_years, 2)} yr`}
                    tone={financeResult.baseline_delta.o1_payback_target_met ? 'success' : 'warning'}
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="IRR / MIRR"
                    value={
                      financeResult.valuation.irr != null
                        ? formatPct(financeResult.valuation.irr * 100, 2)
                        : '—'
                    }
                    sublabel={
                      financeResult.baseline_delta.irr_delta != null
                        ? `ΔIRR: +${formatPct(financeResult.baseline_delta.irr_delta * 100, 2)} · MIRR ${formatPct((financeResult.valuation.mirr ?? 0) * 100, 2)}`
                        : `MIRR: ${formatPct((financeResult.valuation.mirr ?? 0) * 100, 2)}`
                    }
                    tone="blue"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="LCOE &amp; Revenue Split"
                    value={
                      financeResult.lcoe_and_sensitivity.lcoe_eur_per_mwh != null
                        ? `${formatNumber(financeResult.lcoe_and_sensitivity.lcoe_eur_per_mwh, 1)} EUR/MWh`
                        : '—'
                    }
                    sublabel={`Savings ${formatEur(financeResult.revenue_streams.energy_savings_eur)} + FaaS ${formatEur(financeResult.revenue_streams.faas_revenue_eur)}`}
                    tone="violet"
                  />
                </Card>
              </div>

              <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                <ChartCard
                  title="Cumulative Discounted Cashflow & Annual DSCR"
                  description="NPV trajectory over project lifetime alongside annual debt-service coverage ratio."
                  height={320}
                >
                  <EChartsBase option={cashflowDscrOption} height={320} />
                </ChartCard>
                <ChartCard
                  title={`Tornado NPV Sensitivity (±${financeResult.lcoe_and_sensitivity.swing_pct}%)`}
                  description="One-at-a-time NPV swing sorted by impact magnitude across key financial drivers."
                  height={320}
                >
                  <EChartsBase option={tornadoOption} height={320} />
                </ChartCard>
              </div>
            </>
          )}
        </TabsContent>

        {/* ── TAB 2: MICROGRID OUTAGE RESILIENCE ──────────────────────────── */}
        <TabsContent value="resilience" className="mt-3 flex flex-col gap-3">
          <Card>
            <CardHeader
              action={
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setResilienceForm(SAMPLE_RESILIENCE_FORM)
                      setResilienceIsSample(true)
                      void runMicrogridResilience(true)
                    }}
                    disabled={resilienceLoading}
                  >
                    Run labelled sample
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void runMicrogridResilience()}
                    disabled={resilienceLoading}
                  >
                    {resilienceLoading ? 'Evaluating…' : 'Evaluate resilience'}
                  </Button>
                </div>
              }
            >
              <CardTitle>IEEE 1547 / EN 50549 Islanding &amp; N-1 Reserve Audit</CardTitle>
              <CardDescription>
                Simulates a 24-hour grid outage against a zero-backup grid-only baseline, runs a sliding survivability sweep, and checks N-0/N-1 spinning &amp; grid-forming reserve margins.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel htmlFor="res-voll">Value of Lost Load (EUR/kWh)</FieldLabel>
                  <Input
                    id="res-voll"
                    type="number"
                    step="0.5"
                    value={resilienceForm.vollEurPerKwh}
                    onChange={(e) => {
                      setResilienceIsSample(false)
                      setResilienceForm((prev) => ({ ...prev, vollEurPerKwh: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="res-sweep">Sweep outage window (hours)</FieldLabel>
                  <Input
                    id="res-sweep"
                    type="number"
                    value={resilienceForm.sweepWindowHours}
                    onChange={(e) => {
                      setResilienceIsSample(false)
                      setResilienceForm((prev) => ({ ...prev, sweepWindowHours: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="res-bess-kwh">BESS capacity (kWh)</FieldLabel>
                  <Input
                    id="res-bess-kwh"
                    type="number"
                    disabled={parsedEnvId !== null && resilienceForm.useDbAssetsWhenSelected}
                    value={resilienceForm.bessCapacityKwh}
                    onChange={(e) => {
                      setResilienceIsSample(false)
                      setResilienceForm((prev) => ({ ...prev, bessCapacityKwh: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="res-bess-kw">BESS inverter power (kW)</FieldLabel>
                  <Input
                    id="res-bess-kw"
                    type="number"
                    disabled={parsedEnvId !== null && resilienceForm.useDbAssetsWhenSelected}
                    value={resilienceForm.bessPowerKw}
                    onChange={(e) => {
                      setResilienceIsSample(false)
                      setResilienceForm((prev) => ({ ...prev, bessPowerKw: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="res-gen-kw">Backup CHP / generator (kW)</FieldLabel>
                  <Input
                    id="res-gen-kw"
                    type="number"
                    disabled={parsedEnvId !== null && resilienceForm.useDbAssetsWhenSelected}
                    value={resilienceForm.generatorRatedKw}
                    onChange={(e) => {
                      setResilienceIsSample(false)
                      setResilienceForm((prev) => ({ ...prev, generatorRatedKw: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="res-fuel">Fuel reserve (kWh_e)</FieldLabel>
                  <Input
                    id="res-fuel"
                    type="number"
                    disabled={parsedEnvId !== null && resilienceForm.useDbAssetsWhenSelected}
                    value={resilienceForm.generatorFuelKwh}
                    onChange={(e) => {
                      setResilienceIsSample(false)
                      setResilienceForm((prev) => ({ ...prev, generatorFuelKwh: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="res-soc">BESS initial SoC (%)</FieldLabel>
                  <Input
                    id="res-soc"
                    type="number"
                    disabled={parsedEnvId !== null && resilienceForm.useDbAssetsWhenSelected}
                    value={resilienceForm.bessInitialSocPct}
                    onChange={(e) => {
                      setResilienceIsSample(false)
                      setResilienceForm((prev) => ({ ...prev, bessInitialSocPct: e.target.value }))
                    }}
                  />
                </Field>
                <Field>
                  <FieldLabel htmlFor="res-db-hydrate">Hydrate assets from selected DB env</FieldLabel>
                  <div className="flex h-9 items-center gap-2">
                    <Switch
                      id="res-db-hydrate"
                      checked={resilienceForm.useDbAssetsWhenSelected}
                      disabled={parsedEnvId === null}
                      onCheckedChange={(checked) =>
                        setResilienceForm((prev) => ({ ...prev, useDbAssetsWhenSelected: checked }))
                      }
                    />
                    <Text size="xs" tone="soft">
                      {parsedEnvId === null ? 'Select an environment above' : 'Auto-hydrate BESS/PV/CHP'}
                    </Text>
                  </div>
                </Field>
              </div>
            </CardContent>
          </Card>

          {resilienceError && (
            <Alert variant="danger">
              <AlertTitle>Microgrid resilience audit failed</AlertTitle>
              <AlertDescription>{resilienceError}</AlertDescription>
            </Alert>
          )}

          {!resilienceResult ? (
            <EmptyState
              variant="dashed"
              title="No outage resilience audit yet"
              description="Run the labelled 24-hour outage sample or select a database environment to auto-hydrate its BESS, PV, and CHP assets."
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    setResilienceForm(SAMPLE_RESILIENCE_FORM)
                    setResilienceIsSample(true)
                    void runMicrogridResilience(true)
                  }}
                >
                  Run labelled sample
                </Button>
              }
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={verdictBadgeVariant(resilienceResult.verdict)} size="lg">
                  Verdict: {resilienceResult.verdict}
                </Badge>
                <Badge variant={dataSourceBadgeMeta(resilienceResult.data_source).variant}>
                  {dataSourceBadgeMeta(resilienceResult.data_source).label}
                </Badge>
                <Badge variant={resilienceResult.audit.energy_balance_closed ? 'success' : 'danger'}>
                  {resilienceResult.audit.energy_balance_closed
                    ? 'Energy/BESS/Fuel balance closed'
                    : 'Balance check failed'}
                </Badge>
                <Badge variant={resilienceResult.reserve.n1_adequate ? 'success' : 'warning'}>
                  {resilienceResult.reserve.n1_adequate ? 'N-1 reserve adequate' : 'N-1 contingency shortfall'}
                </Badge>
              </div>

              {resilienceResult.hydration_notes.length > 0 && (
                <Alert variant="info">
                  <AlertTitle>Hydration &amp; standards receipt ({resilienceResult.audit.standard_references.join(', ')})</AlertTitle>
                  <AlertDescription>{resilienceResult.hydration_notes.join(' ')}</AlertDescription>
                </Alert>
              )}

              {/* Baseline-delta first KPI row */}
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card className="p-4">
                  <CardStat
                    label="Avoided VOLL vs no-backup baseline"
                    value={formatEur(resilienceResult.baseline_delta.voll_avoided_eur)}
                    sublabel={`Baseline VOLL cost: ${formatEur(resilienceResult.baseline_delta.baseline_voll_cost_eur)}`}
                    tone="success"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Hours survived delta"
                    value={`+${formatNumber(resilienceResult.baseline_delta.hours_survived_delta, 1)} h`}
                    sublabel={`Critical load served: ${formatPct(resilienceResult.outage.critical_load_served_pct, 1)}`}
                    tone={resilienceResult.outage.survived_full_outage ? 'success' : 'warning'}
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Sweep survival probability"
                    value={
                      resilienceResult.sweep
                        ? formatPct(resilienceResult.sweep.survival_probability_pct, 1)
                        : '—'
                    }
                    sublabel={
                      resilienceResult.sweep
                        ? `P10 / P50 / P90: ${formatNumber(resilienceResult.sweep.p10_hours_survived, 1)} / ${formatNumber(resilienceResult.sweep.p50_hours_survived, 1)} / ${formatNumber(resilienceResult.sweep.p90_hours_survived, 1)} h`
                        : 'Sweep not requested'
                    }
                    tone="blue"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="N-1 worst reserve margin"
                    value={`${formatNumber(resilienceResult.reserve.n1_worst_reserve_margin_kw, 1)} kW`}
                    sublabel={`Binding asset: ${resilienceResult.reserve.binding_contingency_asset_id ?? 'None'}`}
                    tone={resilienceResult.reserve.n1_adequate ? 'success' : 'danger'}
                  />
                </Card>
              </div>

              <ChartCard
                title="Islanded Outage Dispatch Stack & BESS SoC"
                description="Hourly PV, BESS discharge, and backup generator/CHP supply stacked against critical load and unserved deficit."
                height={340}
              >
                <EChartsBase option={outageDispatchOption} height={340} />
              </ChartCard>

              <Card>
                <CardHeader>
                  <CardTitle>N-0 / N-1 Contingency Reserve Table</CardTitle>
                  <CardDescription>
                    Required dispatchable capacity: {formatNumber(resilienceResult.reserve.required_capacity_kw, 1)} kW
                    (N-0 available: {formatNumber(resilienceResult.reserve.n0_available_dispatchable_kw, 1)} kW,
                    grid-forming units: {resilienceResult.reserve.n0_grid_forming_units}).
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Outaged Asset</TableHead>
                        <TableHead>Type</TableHead>
                        <TableHead className="text-right">Remaining Dispatchable (kW)</TableHead>
                        <TableHead className="text-right">Reserve Margin (kW)</TableHead>
                        <TableHead className="text-right">Grid-Forming Units</TableHead>
                        <TableHead>Status</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {resilienceResult.reserve.contingencies.map((row) => (
                        <TableRow key={row.outaged_asset_id}>
                          <TableCell className="font-medium">{row.outaged_asset_id}</TableCell>
                          <TableCell className="uppercase">{row.outaged_kind}</TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(row.available_dispatchable_kw, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNumber(row.reserve_margin_kw, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {row.grid_forming_units}
                          </TableCell>
                          <TableCell>
                            <Badge variant={row.adequate ? 'success' : 'danger'} size="sm">
                              {row.adequate ? 'Adequate' : 'Shortfall'}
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

        {/* ── TAB 3: EU RED II/III LEC ENERGY SHARING ─────────────────────── */}
        <TabsContent value="lec" className="mt-3 flex flex-col gap-3">
          <Card>
            <CardHeader
              action={
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => {
                      setLecForm(SAMPLE_LEC_FORM)
                      setLecIsSample(true)
                      void runLecEnergySharing(true)
                    }}
                    disabled={lecLoading}
                  >
                    Run labelled sample
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void runLecEnergySharing()}
                    disabled={lecLoading}
                  >
                    {lecLoading ? 'Evaluating…' : 'Evaluate LEC sharing'}
                  </Button>
                </div>
              }
            >
              <CardTitle>EU RED II Art. 22 / EMD 2024/1711 Allocation &amp; Settlement</CardTitle>
              <CardDescription>
                Compares collective local energy-sharing settlement against standalone individual billing and benchmarks member savings against cooperative Shapley values.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <Field>
                <FieldLabel htmlFor="lec-key">Allocation key</FieldLabel>
                <Select
                  value={lecForm.keyType}
                  onValueChange={(value) => {
                    setLecIsSample(false)
                    setLecForm((prev) => ({ ...prev, keyType: value as AllocationKeyType }))
                  }}
                >
                  <SelectTrigger id="lec-key">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="dynamic_proportional">Dynamic proportional</SelectItem>
                    <SelectItem value="static">Static contractual share</SelectItem>
                    <SelectItem value="priority_weighted">Priority weighted (tiered)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="lec-retail">Retail import tariff (EUR/kWh)</FieldLabel>
                <Input
                  id="lec-retail"
                  type="number"
                  step="0.01"
                  value={lecForm.retailPriceEur}
                  onChange={(e) => {
                    setLecIsSample(false)
                    setLecForm((prev) => ({ ...prev, retailPriceEur: e.target.value }))
                  }}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="lec-fit">Feed-in tariff (EUR/kWh)</FieldLabel>
                <Input
                  id="lec-fit"
                  type="number"
                  step="0.01"
                  value={lecForm.feedInTariffEur}
                  onChange={(e) => {
                    setLecIsSample(false)
                    setLecForm((prev) => ({ ...prev, feedInTariffEur: e.target.value }))
                  }}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="lec-discount">Local grid fee discount (EUR/kWh)</FieldLabel>
                <Input
                  id="lec-discount"
                  type="number"
                  step="0.005"
                  value={lecForm.gridFeeDiscountEur}
                  onChange={(e) => {
                    setLecIsSample(false)
                    setLecForm((prev) => ({ ...prev, gridFeeDiscountEur: e.target.value }))
                  }}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="lec-shapley">Compute Shapley fairness benchmark</FieldLabel>
                <div className="flex h-9 items-center gap-2">
                  <Switch
                    id="lec-shapley"
                    checked={lecForm.includeShapley}
                    onCheckedChange={(checked) =>
                      setLecForm((prev) => ({ ...prev, includeShapley: checked }))
                    }
                  />
                  <Text size="xs" tone="soft">
                    {lecForm.includeShapley ? 'Enabled (exact for ≤ 12 members)' : 'Skipped'}
                  </Text>
                </div>
              </Field>
              <Field>
                <FieldLabel htmlFor="lec-db-hydrate">Hydrate DB building timeseries</FieldLabel>
                <div className="flex h-9 items-center gap-2">
                  <Switch
                    id="lec-db-hydrate"
                    checked={lecForm.hydrateFromDbBuildings}
                    disabled={parsedEnvId === null}
                    onCheckedChange={(checked) =>
                      setLecForm((prev) => ({ ...prev, hydrateFromDbBuildings: checked }))
                    }
                  />
                  <Text size="xs" tone="soft">
                    {parsedEnvId === null ? 'Select an environment above' : 'Use uploaded profiles'}
                  </Text>
                </div>
              </Field>
            </CardContent>
          </Card>

          {lecError && (
            <Alert variant="danger">
              <AlertTitle>LEC energy-sharing study failed</AlertTitle>
              <AlertDescription>{lecError}</AlertDescription>
            </Alert>
          )}

          {!lecResult ? (
            <EmptyState
              variant="dashed"
              title="No LEC sharing settlement yet"
              description="Run the labelled 4-member EU RED II/III sample community or hydrate member profiles from a database environment."
              action={
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    setLecForm(SAMPLE_LEC_FORM)
                    setLecIsSample(true)
                    void runLecEnergySharing(true)
                  }}
                >
                  Run labelled sample
                </Button>
              }
            />
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={dataSourceBadgeMeta(lecResult.data_source).variant}>
                  {dataSourceBadgeMeta(lecResult.data_source).label}
                </Badge>
                <Badge variant={lecResult.conservation_receipt.all_conservation_checks_passed ? 'success' : 'danger'}>
                  {lecResult.conservation_receipt.all_conservation_checks_passed
                    ? 'Energy & financial conservation passed'
                    : 'Conservation check failed'}
                </Badge>
                <Badge variant={lecResult.baseline_delta.individually_rational ? 'success' : 'danger'}>
                  {lecResult.baseline_delta.individually_rational
                    ? 'Individually rational (all members gain)'
                    : 'IR violation'}
                </Badge>
                {lecResult.shapley && (
                  <Badge variant="info">
                    Shapley ({lecResult.shapley.method}) · Core{' '}
                    {lecResult.shapley.axioms.core_stable === true
                      ? 'stable'
                      : lecResult.shapley.axioms.core_stable === false
                        ? 'blocking coalition'
                        : 'MC'}
                  </Badge>
                )}
              </div>

              {lecResult.hydration_notes.length > 0 && (
                <Alert variant="info">
                  <AlertTitle>Community profile provenance</AlertTitle>
                  <AlertDescription>{lecResult.hydration_notes.join(' ')}</AlertDescription>
                </Alert>
              )}

              {/* Baseline-delta first KPI row */}
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card className="p-4">
                  <CardStat
                    label="Community savings vs standalone"
                    value={formatEur(lecResult.baseline_delta.community_savings_eur, 2)}
                    sublabel={
                      lecResult.baseline_delta.community_savings_pct != null
                        ? `${formatPct(lecResult.baseline_delta.community_savings_pct, 1)} bill reduction (${formatEur(lecResult.baseline_delta.standalone_total_bill_eur, 2)} → ${formatEur(lecResult.baseline_delta.community_total_bill_eur, 2)})`
                        : undefined
                    }
                    tone="success"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Grid import reduction"
                    value={`${formatNumber(lecResult.baseline_delta.grid_import_reduction_kwh, 1)} kWh`}
                    sublabel={`Pool utilization: ${formatPct(lecResult.allocation.community.pool_utilization_ratio * 100, 1)}`}
                    tone="blue"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Jain fairness index"
                    value={formatNumber(lecResult.fairness.jain_index_savings, 3)}
                    sublabel={`Per-kWh Jain: ${formatNumber(lecResult.fairness.jain_index_savings_per_kwh, 3)}`}
                    tone="violet"
                  />
                </Card>
                <Card className="p-4">
                  <CardStat
                    label="Gini coefficient (savings)"
                    value={formatNumber(lecResult.fairness.gini_savings, 3)}
                    sublabel={
                      lecResult.shapley_comparison
                        ? `Max |ΔShapley|: ${formatEur(lecResult.shapley_comparison.max_abs_deviation_eur, 2)}`
                        : 'Lower indicates equal share'
                    }
                    tone="yellow"
                  />
                </Card>
              </div>

              <ChartCard
                title="Member Standalone vs Community Bill & Shapley Fair Share"
                description="Compares each member's standalone baseline bill, community settled bill, achieved savings, and cooperative Shapley benchmark."
                height={340}
              >
                <EChartsBase option={lecComparisonOption} height={340} />
              </ChartCard>

              <Card>
                <CardHeader>
                  <CardTitle>Member Settlement &amp; Shapley Audit</CardTitle>
                  <CardDescription>
                    Key: {lecResult.key_type.replace('_', ' ')} · Horizon: {lecResult.horizon_steps} steps ·
                    Residual: {formatEur(lecResult.settlement.reconciliation.savings_residual_eur, 4)}.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Member</TableHead>
                        <TableHead className="text-right">Demand (kWh)</TableHead>
                        <TableHead className="text-right">Allocated (kWh)</TableHead>
                        <TableHead className="text-right">Standalone Bill</TableHead>
                        <TableHead className="text-right">Community Bill</TableHead>
                        <TableHead className="text-right">Savings</TableHead>
                        <TableHead className="text-right">Shapley Value</TableHead>
                        <TableHead>IR</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {lecResult.settlement.members.map((row) => {
                        const shapleyVal = lecResult.shapley?.shapley_values_eur[row.member_id]
                        return (
                          <TableRow key={row.member_id}>
                            <TableCell className="font-medium">{row.member_id}</TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatNumber(row.demand_kwh, 1)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatNumber(row.allocated_kwh, 1)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatEur(row.standalone_bill_eur, 2)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatEur(row.community_bill_eur, 2)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {formatEur(row.savings_eur, 2)}
                            </TableCell>
                            <TableCell className="text-right tabular-nums">
                              {shapleyVal !== undefined ? formatEur(shapleyVal, 2) : '—'}
                            </TableCell>
                            <TableCell>
                              <Badge variant={row.individually_rational ? 'success' : 'danger'} size="sm">
                                {row.individually_rational ? 'Pass' : 'Fail'}
                              </Badge>
                            </TableCell>
                          </TableRow>
                        )
                      })}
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
