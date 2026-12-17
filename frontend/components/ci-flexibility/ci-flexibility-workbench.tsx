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
  BoltWorkbenchIcon,
  BuildingEnvIcon,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardStat,
  CardTitle,
  CheckWorkbenchIcon,
  FieldLabel,
  FlameWorkbenchIcon,
  HeatPumpWorkbenchIcon,
  Input,
  PageHeader,
  PeakBatteryIcon,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SkeletonChart,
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
import { useChartTheme, withAlpha, type ChartTheme } from '@/hooks/use-chart-theme'
import {
  evaluateChillerTes,
  evaluateColdChainDr,
  evaluateDatacenterFlex,
  evaluateIndustrialBatchDr,
  getEnvironments,
  type ChillerTesRequest,
  type ChillerTesResponse,
  type ColdChainDRRequest,
  type ColdChainDRResponse,
  type DatacenterFlexRequest,
  type DatacenterFlexResponse,
  type Environment,
  type HydratedEnvironmentMetadata,
  type IndustrialBatchDRRequest,
  type IndustrialBatchDRResponse,
} from '@/lib/api'

type StudioTab = 'industrial' | 'cold-chain' | 'datacenter' | 'chiller-tes'

const HOURS_24 = Array.from({ length: 24 }, (_, idx) => `${String(idx).padStart(2, '0')}:00`)

const INDUSTRIAL_PRICES_EUR_MWH = [
  42, 38, 35, 34, 36, 48, 78, 124, 148, 132, 92, 68,
  62, 66, 84, 118, 172, 194, 178, 138, 96, 72, 54, 44,
]

const INDUSTRIAL_BASE_LOAD_KW = [
  32, 30, 28, 28, 30, 34, 40, 46, 50, 52, 50, 48,
  48, 48, 46, 48, 52, 54, 50, 44, 40, 36, 34, 32,
]

const COLD_CHAIN_AMBIENT_C = [
  14.0, 13.4, 13.0, 12.8, 13.2, 14.6, 16.8, 19.5, 22.0, 24.5, 26.5, 28.0,
  29.0, 29.5, 29.0, 28.0, 26.2, 24.2, 21.8, 19.8, 18.2, 16.8, 15.6, 14.6,
]

const COLD_CHAIN_PRICE_EUR_KWH = [
  0.07, 0.06, 0.05, 0.05, 0.06, 0.09, 0.14, 0.22, 0.28, 0.24, 0.16, 0.12,
  0.11, 0.13, 0.18, 0.26, 0.35, 0.39, 0.34, 0.26, 0.18, 0.13, 0.10, 0.08,
]

const DC_BASE_IT_KW = [
  165, 160, 155, 155, 160, 170, 185, 205, 225, 235, 240, 245,
  240, 235, 230, 240, 255, 260, 250, 230, 210, 195, 180, 170,
]

const DC_AMBIENT_C = [
  10.8, 10.2, 9.8, 9.6, 10.0, 11.4, 13.6, 16.2, 18.6, 20.8, 22.2, 23.2,
  24.0, 24.5, 24.0, 23.0, 21.2, 19.4, 17.4, 15.8, 14.4, 13.2, 12.2, 11.4,
]

const DC_PRICE_EUR_KWH = [
  0.06, 0.05, 0.05, 0.05, 0.06, 0.09, 0.13, 0.19, 0.25, 0.21, 0.15, 0.12,
  0.11, 0.12, 0.16, 0.23, 0.32, 0.36, 0.33, 0.24, 0.17, 0.12, 0.09, 0.07,
]

const CHILLER_COOLING_KW_TH = [
  42, 38, 36, 36, 40, 56, 92, 142, 196, 242, 286, 322,
  342, 352, 346, 324, 288, 236, 176, 132, 96, 74, 58, 48,
]

const CHILLER_AMBIENT_C = [
  15.0, 14.2, 13.8, 13.5, 14.0, 15.6, 18.2, 21.2, 24.2, 26.8, 29.2, 31.0,
  32.4, 33.0, 32.5, 31.2, 29.0, 26.5, 23.8, 21.2, 19.2, 17.6, 16.5, 15.6,
]

const CHILLER_PRICE_EUR_KWH = [
  0.06, 0.05, 0.05, 0.05, 0.06, 0.09, 0.14, 0.21, 0.27, 0.25, 0.20, 0.18,
  0.19, 0.23, 0.27, 0.33, 0.37, 0.35, 0.29, 0.22, 0.16, 0.12, 0.09, 0.07,
]

function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === 'AbortError'
}

function fmt(value: number | undefined | null, digits = 2): string {
  if (value === undefined || value === null || !Number.isFinite(value)) return '—'
  return value.toFixed(digits)
}

function parsePositive(raw: string, fallback: number, min = 0): number {
  const parsed = Number(raw)
  if (!Number.isFinite(parsed) || parsed < min) return fallback
  return parsed
}

function baseChartGrid(theme: ChartTheme): EChartsOption {
  return {
    backgroundColor: 'transparent',
    tooltip: {
      trigger: 'axis',
      backgroundColor: theme.tooltipBg,
      borderColor: theme.tooltipBorder,
      textStyle: { color: theme.tooltipText, fontSize: 12 },
    },
    legend: {
      top: 0,
      textStyle: { color: theme.softColor, fontSize: 12 },
    },
    grid: { left: 54, right: 56, top: 56, bottom: 32 },
  }
}

function ProvenanceBanner({ meta }: { meta: HydratedEnvironmentMetadata | null }) {
  if (!meta) return null
  return (
    <Alert variant="info" className="py-3">
      <AlertTitle className="flex flex-wrap items-center gap-2 text-xs font-semibold">
        <span>Hydrated from environment: {meta.environment_name}</span>
        <Badge variant="brand" size="sm">
          {meta.country}
        </Badge>
        <Badge variant="neutral" size="sm">
          EF {meta.default_emission_factor_kg_per_kwh.toFixed(3)} kgCO₂/kWh
        </Badge>
        {meta.transformer_capacity_kw !== null && (
          <Badge variant="neutral" size="sm">
            Transformer {meta.transformer_capacity_kw.toFixed(0)} kW
          </Badge>
        )}
        {meta.solar_pv_kw > 0 && (
          <Badge variant="pv_generation" size="sm">
            PV {meta.solar_pv_kw.toFixed(1)} kW
          </Badge>
        )}
        {meta.battery_capacity_kwh > 0 && (
          <Badge variant="info" size="sm">
            Battery {meta.battery_capacity_kwh.toFixed(0)} kWh
          </Badge>
        )}
      </AlertTitle>
      <AlertDescription className="mt-1 text-xs">
        {meta.applied_fields.length > 0
          ? `Applied DB parameters: ${meta.applied_fields.join(', ')}.`
          : 'Owned environment validated; explicit form inputs kept.'}
      </AlertDescription>
    </Alert>
  )
}

export function CiFlexibilityWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken ?? ''
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<StudioTab>('industrial')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [runNonce, setRunNonce] = useState<number>(0)

  // Editable controls per tab
  const [indPeakTariff, setIndPeakTariff] = useState<string>('12')
  const [indDrIncentive, setIndDrIncentive] = useState<string>('190')
  const [indCarbonPrice, setIndCarbonPrice] = useState<string>('80')
  const [indSiteCap, setIndSiteCap] = useState<string>('240')

  const [ccRefrigerant, setCcRefrigerant] = useState<'co2_r744' | 'ammonia_r717'>('co2_r744')
  const [ccCoolMax, setCcCoolMax] = useState<string>('250')
  const [ccPeakCharge, setCcPeakCharge] = useState<string>('9')

  const [dcCooling, setDcCooling] = useState<'air' | 'liquid' | 'direct_to_chip'>('liquid')
  const [dcWhrEnabled, setDcWhrEnabled] = useState<boolean>(true)
  const [dcHeatPrice, setDcHeatPrice] = useState<string>('0.045')
  const [dcUpsKwh, setDcUpsKwh] = useState<string>('380')

  const [tesType, setTesType] = useState<'ice' | 'chilled_water'>('ice')
  const [tesCapacity, setTesCapacity] = useState<string>('850')
  const [chillerMaxKw, setChillerMaxKw] = useState<string>('420')
  const [chillerDemandCharge, setChillerDemandCharge] = useState<string>('12')

  // Results & async state per tab
  const [loading, setLoading] = useState<boolean>(false)
  const [error, setError] = useState<string | null>(null)
  const [industrialResult, setIndustrialResult] = useState<IndustrialBatchDRResponse | null>(null)
  const [coldChainResult, setColdChainResult] = useState<ColdChainDRResponse | null>(null)
  const [datacenterResult, setDatacenterResult] = useState<DatacenterFlexResponse | null>(null)
  const [chillerResult, setChillerResult] = useState<ChillerTesResponse | null>(null)

  const environmentId = useMemo<number | null>(() => {
    if (selectedEnvId === 'none') return null
    const parsed = Number(selectedEnvId)
    return Number.isInteger(parsed) && parsed > 0 ? parsed : null
  }, [selectedEnvId])

  // Load owned environments once authenticated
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

  // Auto-run active tab evaluation whenever token, tab, environment, or manual trigger changes
  useEffect(() => {
    if (!token) return
    let cancelled = false
    const controller = new AbortController()

    async function executeActiveEvaluation() {
      setLoading(true)
      setError(null)
      try {
        if (activeTab === 'industrial') {
          const capParsed = indSiteCap.trim() === '' ? null : parsePositive(indSiteCap, 240, 1)
          const payload: IndustrialBatchDRRequest = {
            environment_id: environmentId,
            dt_hours: 1.0,
            electricity_price_eur_per_mwh: INDUSTRIAL_PRICES_EUR_MWH,
            base_load_kw: INDUSTRIAL_BASE_LOAD_KW,
            p_site_max_kw: capParsed,
            grid_ef_kg_per_kwh: environmentId ? null : 0.389,
            carbon_price_eur_per_tco2: parsePositive(indCarbonPrice, 80, 0),
            peak_tariff_eur_per_kw: parsePositive(indPeakTariff, 12, 0),
            jobs: [
              {
                job_id: 'prep_batch',
                duration_steps: 2,
                power_kw: 45,
                release_step: 0,
                deadline_step: 10,
              },
              {
                job_id: 'thermal_cure',
                duration_steps: 3,
                power_kw: 75,
                release_step: 2,
                deadline_step: 20,
                predecessors: ['prep_batch'],
              },
              {
                job_id: 'packaging_line',
                duration_steps: 2,
                power_kw: 35,
                release_step: 6,
                deadline_step: 24,
                predecessors: ['thermal_cure'],
                interruptible: true,
                shed_compensation_eur_per_mwh: 260,
              },
            ],
            dr_events: [
              {
                event_id: 'gopacs_evening_peak',
                start_step: 16,
                end_step: 20,
                incentive_eur_per_mwh: parsePositive(indDrIncentive, 190, 0),
                target_shed_kw: 90,
              },
            ],
          }
          const data = await evaluateIndustrialBatchDr(token, payload, { signal: controller.signal })
          if (!cancelled) setIndustrialResult(data)
        } else if (activeTab === 'cold-chain') {
          const payload: ColdChainDRRequest = {
            environment_id: environmentId,
            step_hours: 1.0,
            t_ambient_c: COLD_CHAIN_AMBIENT_C,
            import_price_eur_per_kwh: COLD_CHAIN_PRICE_EUR_KWH,
            c_air_kwh_per_k: 32.0,
            c_product_kwh_per_k: 400.0,
            ua_wall_kw_per_k: 2.3,
            ua_air_product_kw_per_k: 14.0,
            q_cool_max_kw: parsePositive(ccCoolMax, 250, 10),
            t_product_min_c: -22.0,
            t_product_max_c: -18.0,
            t_air_min_c: -24.0,
            t_air_max_c: -17.0,
            t_setpoint_c: -19.0,
            refrigerant: ccRefrigerant,
            pv_kw: null,
            grid_emission_factor_kg_per_kwh: environmentId ? null : 0.389,
            q_infiltration_kw: 10.0,
            aux_elec_kw: 6.0,
            peak_demand_charge_eur_per_kw: parsePositive(ccPeakCharge, 9, 0),
            include_timeseries: true,
          }
          const data = await evaluateColdChainDr(token, payload, { signal: controller.signal })
          if (!cancelled) setColdChainResult(data)
        } else if (activeTab === 'datacenter') {
          const upsCap = parsePositive(dcUpsKwh, 380, 0)
          const payload: DatacenterFlexRequest = {
            environment_id: environmentId,
            dt_hours: 1.0,
            base_it_kw: DC_BASE_IT_KW,
            ambient_temp_c: DC_AMBIENT_C,
            electricity_price_eur_per_kwh: DC_PRICE_EUR_KWH,
            cooling_type: dcCooling,
            deferrable_workloads: [
              {
                job_id: 'ml_batch_train',
                release_step: 0,
                deadline_step: 20,
                energy_kwh: 220,
                p_max_kw: 55,
              },
              {
                job_id: 'nightly_etl',
                release_step: 6,
                deadline_step: 24,
                energy_kwh: 100,
                p_max_kw: 35,
              },
            ],
            ups:
              upsCap > 0
                ? {
                    enabled: true,
                    capacity_kwh: upsCap,
                    p_charge_max_kw: Math.round(upsCap * 0.3),
                    p_discharge_max_kw: Math.round(upsCap * 0.3),
                    autonomy_minutes: 10,
                  }
                : null,
            enable_waste_heat_recovery: dcWhrEnabled,
            renewable_kw: null,
            demand_charge_eur_per_kw: 10.0,
            grid_emission_factor_kg_per_kwh: environmentId ? null : 0.389,
            heat_price_eur_per_kwh: parsePositive(dcHeatPrice, 0.045, 0),
            t_dh_supply_c: 65.0,
          }
          const data = await evaluateDatacenterFlex(token, payload, { signal: controller.signal })
          if (!cancelled) setDatacenterResult(data)
        } else {
          const tesCap = parsePositive(tesCapacity, 850, 0)
          const payload: ChillerTesRequest = {
            environment_id: environmentId,
            step_hours: 1.0,
            cooling_demand_kw_th: CHILLER_COOLING_KW_TH,
            ambient_temp_c: CHILLER_AMBIENT_C,
            import_price_eur_per_kwh: CHILLER_PRICE_EUR_KWH,
            chiller: {
              q_max_kw_th: parsePositive(chillerMaxKw, 420, 10),
              cop_nominal: 4.5,
              min_plr: 0.2,
              ice_cop_factor: 0.72,
              free_cooling_enabled: true,
            },
            tes: {
              storage_type: tesType,
              capacity_kwh_th: tesCap,
              max_charge_kw_th: Math.round(tesCap * 0.25),
              max_discharge_kw_th: Math.round(tesCap * 0.3),
              eta_charge: 0.95,
              eta_discharge: 0.95,
              standby_gain_per_hour: 0.005,
            },
            pv_kw: null,
            emission_factor_kg_per_kwh: environmentId ? null : 0.389,
            demand_charge_eur_per_kw: parsePositive(chillerDemandCharge, 12, 0),
          }
          const data = await evaluateChillerTes(token, payload, { signal: controller.signal })
          if (!cancelled) setChillerResult(data)
        }
      } catch (err) {
        if (!cancelled && !isAbortError(err)) {
          setError(err instanceof Error ? err.message : 'Failed to evaluate C&I flexibility scenario.')
        }
      } finally {
        if (!cancelled) setLoading(false)
      }
    }

    void executeActiveEvaluation()
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [
    token,
    activeTab,
    environmentId,
    runNonce,
    ccRefrigerant,
    dcCooling,
    dcWhrEnabled,
    tesType,
    indPeakTariff,
    indDrIncentive,
    indCarbonPrice,
    indSiteCap,
    ccCoolMax,
    ccPeakCharge,
    dcHeatPrice,
    dcUpsKwh,
    tesCapacity,
    chillerMaxKw,
    chillerDemandCharge,
  ])

  const industrialChartOption = useMemo<EChartsOption>(() => {
    const base = baseChartGrid(chartTheme)
    if (!industrialResult) return base
    return {
      ...base,
      xAxis: {
        type: 'category',
        data: HOURS_24,
        axisLabel: { color: chartTheme.axisColor },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Load (kW)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'EUR/MWh',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Baseline ASAP (kW)',
          type: 'line',
          step: 'middle',
          data: industrialResult.baseline.total_load_kw,
          lineStyle: { color: chartTheme.status.gray, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.status.gray },
        },
        {
          name: 'Optimized DR (kW)',
          type: 'line',
          step: 'middle',
          data: industrialResult.optimized.total_load_kw,
          lineStyle: { color: chartTheme.accent, width: 2.5 },
          itemStyle: { color: chartTheme.accent },
          areaStyle: { color: withAlpha(chartTheme.accent, 0.14) },
        },
        {
          name: 'Wholesale Price (EUR/MWh)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: INDUSTRIAL_PRICES_EUR_MWH,
          lineStyle: { color: chartTheme.status.emerald, width: 1.8 },
          itemStyle: { color: chartTheme.status.emerald },
        },
      ],
    }
  }, [chartTheme, industrialResult])

  const coldChainChartOption = useMemo<EChartsOption>(() => {
    const base = baseChartGrid(chartTheme)
    const baseTs = coldChainResult?.baseline.timeseries
    const flexTs = coldChainResult?.flexible.timeseries
    if (!baseTs || !flexTs) return base
    return {
      ...base,
      xAxis: {
        type: 'category',
        data: HOURS_24,
        axisLabel: { color: chartTheme.axisColor },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Grid Import (kW)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Product Temp (°C)',
          min: -24,
          max: -16,
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Baseline Import (kW)',
          type: 'bar',
          data: baseTs.grid_import_kw,
          itemStyle: { color: withAlpha(chartTheme.status.gray, 0.45) },
        },
        {
          name: 'Flexible Import (kW)',
          type: 'bar',
          data: flexTs.grid_import_kw,
          itemStyle: { color: withAlpha(chartTheme.accent, 0.8) },
        },
        {
          name: 'Flexible Product Temp (°C)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: flexTs.t_product_c,
          lineStyle: { color: chartTheme.status.cyan, width: 2.5 },
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Baseline Product Temp (°C)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: baseTs.t_product_c,
          lineStyle: { color: chartTheme.status.orange, width: 1.5, type: 'dashed' },
          itemStyle: { color: chartTheme.status.orange },
        },
      ],
    }
  }, [chartTheme, coldChainResult])

  const datacenterChartOption = useMemo<EChartsOption>(() => {
    const base = baseChartGrid(chartTheme)
    if (!datacenterResult) return base
    return {
      ...base,
      xAxis: {
        type: 'category',
        data: HOURS_24,
        axisLabel: { color: chartTheme.axisColor },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (kW)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'UPS SoC (kWh)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Baseline Grid Import (kW)',
          type: 'line',
          data: datacenterResult.baseline.p_grid_import_kw_series,
          lineStyle: { color: chartTheme.status.gray, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.status.gray },
        },
        {
          name: 'Flexible Grid Import (kW)',
          type: 'line',
          data: datacenterResult.flexible.p_grid_import_kw_series,
          lineStyle: { color: chartTheme.accent, width: 2.5 },
          itemStyle: { color: chartTheme.accent },
          areaStyle: { color: withAlpha(chartTheme.accent, 0.14) },
        },
        {
          name: 'Flexible IT Load (kW)',
          type: 'line',
          data: datacenterResult.flexible.p_it_total_kw_series,
          lineStyle: { color: chartTheme.status.blue, width: 2 },
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          name: 'UPS SoC (kWh)',
          type: 'line',
          yAxisIndex: 1,
          data: datacenterResult.flexible.soc_kwh_series.slice(0, 24),
          lineStyle: { color: chartTheme.status.emerald, width: 2 },
          itemStyle: { color: chartTheme.status.emerald },
        },
      ],
    }
  }, [chartTheme, datacenterResult])

  const chillerChartOption = useMemo<EChartsOption>(() => {
    const base = baseChartGrid(chartTheme)
    if (!chillerResult) return base
    return {
      ...base,
      xAxis: {
        type: 'category',
        data: HOURS_24,
        axisLabel: { color: chartTheme.axisColor },
        axisLine: { lineStyle: { color: chartTheme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Grid Import (kW)',
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'TES SoC (%)',
          min: 0,
          max: 100,
          nameTextStyle: { color: chartTheme.axisColor },
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Baseline Direct Cooling Import (kW)',
          type: 'line',
          data: chillerResult.baseline.series.grid_import_kw,
          lineStyle: { color: chartTheme.status.gray, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.status.gray },
        },
        {
          name: 'Flexible TES Plant Import (kW)',
          type: 'line',
          data: chillerResult.flexible.series.grid_import_kw,
          lineStyle: { color: chartTheme.accent, width: 2.5 },
          itemStyle: { color: chartTheme.accent },
          areaStyle: { color: withAlpha(chartTheme.accent, 0.14) },
        },
        {
          name: 'TES State of Charge (%)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: chillerResult.flexible.series.tes_soc.slice(0, 24).map((v) => Number((v * 100).toFixed(1))),
          lineStyle: { color: chartTheme.status.cyan, width: 2.2 },
          itemStyle: { color: chartTheme.status.cyan },
        },
      ],
    }
  }, [chartTheme, chillerResult])

  const activeHydration =
    activeTab === 'industrial'
      ? industrialResult?.hydrated_from_environment ?? null
      : activeTab === 'cold-chain'
        ? coldChainResult?.hydrated_from_environment ?? null
        : activeTab === 'datacenter'
          ? datacenterResult?.hydrated_from_environment ?? null
          : chillerResult?.hydrated_from_environment ?? null

  return (
    <DashboardPageShell
      maxWidth="7xl"
      header={
        <PageHeader
          eyebrow="Commercial & Industrial Flexibility"
          icon={<BuildingEnvIcon className="size-4" />}
          title="C&I Demand-Response Flexibility Studio"
          description="Evaluate baseline-vs-flexible demand response across industrial batch DAGs, HACCP cold-chain storage, data center waste-heat recovery, and commercial chiller TES."
          badge={
            <Badge variant="outline" size="sm">
              Sample scenario (labelled)
            </Badge>
          }
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-60">
                <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                  <SelectTrigger aria-label="Hydrate from environment">
                    <SelectValue placeholder="Standalone preset (no DB hydration)" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">Standalone preset (no DB hydration)</SelectItem>
                    {environments.map((env) => (
                      <SelectItem key={env.id} value={String(env.id)}>
                        {env.name} ({env.country})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Button
                type="button"
                size="sm"
                onClick={() => setRunNonce((n) => n + 1)}
                disabled={loading || !token}
              >
                {loading ? 'Evaluating…' : 'Re-run evaluation'}
              </Button>
            </div>
          }
        />
      }
    >
      <ProvenanceBanner meta={activeHydration} />

      {error && (
        <Alert variant="danger">
          <AlertTitle>Evaluation failed</AlertTitle>
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}

      <Tabs value={activeTab} onValueChange={(val) => setActiveTab(val as StudioTab)}>
        <TabsList className="flex flex-wrap">
          <TabsTrigger value="industrial">Industrial Batch DR</TabsTrigger>
          <TabsTrigger value="cold-chain">HACCP Cold-Chain</TabsTrigger>
          <TabsTrigger value="datacenter">Data Center &amp; Waste Heat</TabsTrigger>
          <TabsTrigger value="chiller-tes">Chiller Cooling TES</TabsTrigger>
        </TabsList>

        {/* ── TAB 1: INDUSTRIAL BATCH DR ───────────────────────────────────── */}
        <TabsContent value="industrial" className="mt-4 flex flex-col gap-4">
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-3">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <BoltWorkbenchIcon className="size-4" />
                  Befo Almelo Batch DAG + GOPACS DR Window
                </CardTitle>
                <CardDescription>
                  3-stage precedence-constrained batch production with wholesale prices (EUR/MWh), carbon pricing, and evening DR event settlement.
                </CardDescription>
              </div>
              <Badge variant="outline" size="sm">
                Sample scenario (labelled)
              </Badge>
            </CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="ind-peak-tariff" className="text-xs text-(--text-soft)">
                  Peak tariff (EUR/kW)
                </FieldLabel>
                <Input
                  id="ind-peak-tariff"
                  type="number"
                  min={0}
                  step="1"
                  value={indPeakTariff}
                  onChange={(e) => setIndPeakTariff(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="ind-dr-inc" className="text-xs text-(--text-soft)">
                  GOPACS incentive (EUR/MWh)
                </FieldLabel>
                <Input
                  id="ind-dr-inc"
                  type="number"
                  min={0}
                  step="10"
                  value={indDrIncentive}
                  onChange={(e) => setIndDrIncentive(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="ind-carbon" className="text-xs text-(--text-soft)">
                  Carbon price (EUR/tCO₂)
                </FieldLabel>
                <Input
                  id="ind-carbon"
                  type="number"
                  min={0}
                  step="5"
                  value={indCarbonPrice}
                  onChange={(e) => setIndCarbonPrice(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="ind-cap" className="text-xs text-(--text-soft)">
                  Site cap (kW, blank = LEC)
                </FieldLabel>
                <Input
                  id="ind-cap"
                  type="number"
                  min={1}
                  step="10"
                  value={indSiteCap}
                  onChange={(e) => setIndSiteCap(e.target.value)}
                />
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Net DR Value"
                  value={fmt(industrialResult?.net_dr_value_eur)}
                  unit="EUR"
                  tone="success"
                  sublabel={`Baseline ${fmt(industrialResult?.baseline_total_cost_eur)} → Opt ${fmt(industrialResult?.optimized_total_cost_eur)} EUR`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Peak Demand Reduction"
                  value={fmt(industrialResult?.peak_demand_reduction_kw, 1)}
                  unit="kW"
                  tone="brand"
                  sublabel={`Tariff savings ${fmt(industrialResult?.peak_tariff_savings_eur)} EUR`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Shifted / Shed Jobs"
                  value={
                    industrialResult
                      ? `${industrialResult.shifted_job_count} / ${industrialResult.shed_job_count}`
                      : '—'
                  }
                  tone="blue"
                  sublabel={`DR incentive ${fmt(industrialResult?.dr_incentive_eur)} EUR`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Reconciliation"
                  value={
                    industrialResult?.energy_reconciled && industrialResult?.cost_reconciled
                      ? 'Verified'
                      : 'Pending'
                  }
                  tone={
                    industrialResult?.energy_reconciled && industrialResult?.cost_reconciled
                      ? 'success'
                      : 'warning'
                  }
                  icon={<CheckWorkbenchIcon />}
                  sublabel={`CO₂ reduced ${fmt(industrialResult?.co2_reduction_kg, 1)} kg`}
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Baseline ASAP vs Optimized Load &amp; Wholesale Price</CardTitle>
              <CardDescription>
                24-hour site load profile (kW) against day-ahead wholesale tariff (EUR/MWh).
              </CardDescription>
            </CardHeader>
            <CardContent>
              {loading && !industrialResult ? (
                <SkeletonChart className="h-[300px]" />
              ) : (
                <EChartsBase option={industrialChartOption} height={300} loading={loading} />
              )}
            </CardContent>
          </Card>

          {industrialResult && (
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Batch Job Schedule Comparison</CardTitle>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Job ID</TableHead>
                      <TableHead>Baseline Start (h)</TableHead>
                      <TableHead>Optimized Start (h)</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {industrialResult.baseline.topological_order.map((jobId) => {
                      const baseStart = industrialResult.baseline.schedule[jobId]
                      const optStart = industrialResult.optimized.schedule[jobId]
                      const status =
                        optStart === null
                          ? 'Shed'
                          : optStart !== baseStart
                            ? 'Shifted'
                            : 'Unchanged'
                      return (
                        <TableRow key={jobId}>
                          <TableCell className="font-mono text-xs">{jobId}</TableCell>
                          <TableCell className="tabular-nums">{baseStart ?? '—'}</TableCell>
                          <TableCell className="tabular-nums">{optStart ?? 'Shed'}</TableCell>
                          <TableCell>
                            <Badge
                              variant={
                                status === 'Shifted'
                                  ? 'brand'
                                  : status === 'Shed'
                                    ? 'warning'
                                    : 'neutral'
                              }
                              size="sm"
                            >
                              {status}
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

        {/* ── TAB 2: HACCP COLD-CHAIN ─────────────────────────────────────── */}
        <TabsContent value="cold-chain" className="mt-4 flex flex-col gap-4">
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-3">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <HeatPumpWorkbenchIcon className="size-4" />
                  Dutch R744 Refrigerated Logistics Warehouse
                </CardTitle>
                <CardDescription>
                  Two-node air/product thermal-inertia precooling within strict HACCP product bounds (−22 °C to −18 °C).
                </CardDescription>
              </div>
              <Badge variant="outline" size="sm">
                Sample scenario (labelled)
              </Badge>
            </CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-3">
              <div className="flex flex-col gap-1">
                <Text as="span" size="xs" tone="soft">
                  Refrigerant cycle
                </Text>
                <Select
                  value={ccRefrigerant}
                  onValueChange={(v) => setCcRefrigerant(v as 'co2_r744' | 'ammonia_r717')}
                >
                  <SelectTrigger aria-label="Refrigerant cycle">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="co2_r744">Transcritical CO₂ (R-744)</SelectItem>
                    <SelectItem value="ammonia_r717">Industrial Ammonia (R-717)</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="cc-qmax" className="text-xs text-(--text-soft)">
                  Max cooling capacity (kW_th)
                </FieldLabel>
                <Input
                  id="cc-qmax"
                  type="number"
                  min={20}
                  step="10"
                  value={ccCoolMax}
                  onChange={(e) => setCcCoolMax(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="cc-peak" className="text-xs text-(--text-soft)">
                  Peak demand charge (EUR/kW)
                </FieldLabel>
                <Input
                  id="cc-peak"
                  type="number"
                  min={0}
                  step="1"
                  value={ccPeakCharge}
                  onChange={(e) => setCcPeakCharge(e.target.value)}
                />
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Total Cost Savings"
                  value={fmt(coldChainResult?.kpis.cost_savings_eur)}
                  unit="EUR"
                  tone="success"
                  sublabel={
                    coldChainResult
                      ? `${fmt(coldChainResult.kpis.cost_savings_pct, 1)}% vs thermostatic baseline`
                      : undefined
                  }
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Peak Demand Reduction"
                  value={fmt(coldChainResult?.kpis.peak_demand_reduction_kw, 1)}
                  unit="kW"
                  tone="brand"
                  sublabel={`Seasonal COP ${fmt(coldChainResult?.kpis.flexible_seasonal_cop, 2)}`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="HACCP Compliance"
                  value={fmt(coldChainResult?.kpis.flexible_haccp_compliance_pct, 1)}
                  unit="%"
                  tone="success"
                  sublabel={`Thermal battery ${fmt(coldChainResult?.thermal_battery_capacity_kwh_th, 0)} kWh_th`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Dominance & Terminal State"
                  value={
                    coldChainResult?.kpis.cost_dominance_verified &&
                    coldChainResult?.kpis.terminal_state_verified
                      ? 'Verified'
                      : 'Pending'
                  }
                  tone={coldChainResult?.kpis.cost_dominance_verified ? 'success' : 'warning'}
                  icon={<CheckWorkbenchIcon />}
                  sublabel={`CO₂ avoided ${fmt(coldChainResult?.kpis.co2_avoided_kg, 1)} kg`}
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Refrigeration Grid Import &amp; Product Temperature Trajectory</CardTitle>
              <CardDescription>
                Baseline thermostatic hold vs flexible thermal-inertia dispatch keeping product temperature strictly inside HACCP limits.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {loading && !coldChainResult ? (
                <SkeletonChart className="h-[300px]" />
              ) : (
                <EChartsBase option={coldChainChartOption} height={300} loading={loading} />
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* ── TAB 3: DATA CENTER & WASTE HEAT ─────────────────────────────── */}
        <TabsContent value="datacenter" className="mt-4 flex flex-col gap-4">
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-3">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <FlameWorkbenchIcon className="size-4" />
                  Eindhoven Edge Data Center + District Waste-Heat Recovery
                </CardTitle>
                <CardDescription>
                  Deferrable compute workload shifting, N+1 UPS autonomy reserve, district heating export, and ISO/IEC 30134 PUE/ERF/WUE metrics.
                </CardDescription>
              </div>
              <Badge variant="outline" size="sm">
                Sample scenario (labelled)
              </Badge>
            </CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="flex flex-col gap-1">
                <Text as="span" size="xs" tone="soft">
                  Cooling architecture
                </Text>
                <Select
                  value={dcCooling}
                  onValueChange={(v) => setDcCooling(v as 'air' | 'liquid' | 'direct_to_chip')}
                >
                  <SelectTrigger aria-label="Cooling architecture">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="liquid">Liquid cooling (high-grade WHR)</SelectItem>
                    <SelectItem value="direct_to_chip">Direct-to-chip liquid</SelectItem>
                    <SelectItem value="air">Air-cooled economizer</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="dc-heat-price" className="text-xs text-(--text-soft)">
                  District heat price (EUR/kWh_th)
                </FieldLabel>
                <Input
                  id="dc-heat-price"
                  type="number"
                  min={0}
                  step="0.005"
                  value={dcHeatPrice}
                  onChange={(e) => setDcHeatPrice(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="dc-ups-kwh" className="text-xs text-(--text-soft)">
                  UPS capacity (kWh)
                </FieldLabel>
                <Input
                  id="dc-ups-kwh"
                  type="number"
                  min={0}
                  step="20"
                  value={dcUpsKwh}
                  onChange={(e) => setDcUpsKwh(e.target.value)}
                />
              </div>
              <div className="flex items-center justify-between rounded-md border border-(--border-subtle) px-3 py-2">
                <Text as="span" size="xs" tone="soft">
                  Waste-heat recovery
                </Text>
                <Switch
                  checked={dcWhrEnabled}
                  onCheckedChange={setDcWhrEnabled}
                  aria-label="Enable waste-heat recovery"
                />
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Net Flexibility Value"
                  value={fmt(datacenterResult?.net_flexibility_value_eur)}
                  unit="EUR"
                  tone="success"
                  sublabel={`WHR revenue ${fmt(datacenterResult?.waste_heat_revenue_eur)} EUR`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Peak Grid Reduction"
                  value={fmt(datacenterResult?.peak_reduction_kw, 1)}
                  unit="kW"
                  tone="brand"
                  sublabel={`${fmt(datacenterResult?.peak_reduction_pct, 1)}% peak shaved`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="ISO/IEC 30134 PUE / ERF"
                  value={
                    datacenterResult
                      ? `${fmt(datacenterResult.flexible.pue, 2)} / ${fmt(datacenterResult.flexible.erf * 100, 1)}%`
                      : '—'
                  }
                  tone="blue"
                  sublabel={
                    datacenterResult
                      ? `ERF Δ +${fmt(datacenterResult.kpi_deltas.erf_delta * 100, 1)} pp`
                      : undefined
                  }
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="All Physics Reconciled"
                  value={datacenterResult?.all_reconciled ? 'Verified' : 'Pending'}
                  tone={datacenterResult?.all_reconciled ? 'success' : 'warning'}
                  icon={<CheckWorkbenchIcon />}
                  sublabel={`CO₂ reduced ${fmt(datacenterResult?.co2_reduction_kg, 1)} kg`}
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Data Center Grid Import, IT Load &amp; N+1 UPS SoC</CardTitle>
              <CardDescription>
                Workload shifting and N+1 UPS peak shaving strictly preserving mandatory autonomy reserve.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {loading && !datacenterResult ? (
                <SkeletonChart className="h-[300px]" />
              ) : (
                <EChartsBase option={datacenterChartOption} height={300} loading={loading} />
              )}
            </CardContent>
          </Card>
        </TabsContent>

        {/* ── TAB 4: CHILLER COOLING TES ──────────────────────────────────── */}
        <TabsContent value="chiller-tes" className="mt-4 flex flex-col gap-4">
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 pb-3">
              <div>
                <CardTitle className="flex items-center gap-2 text-base">
                  <PeakBatteryIcon className="size-4" />
                  Innova Office Summer Cooling + Ice / Chilled-Water TES
                </CardTitle>
                <CardDescription>
                  Commercial chiller part-load ESEER/IPLV dispatch comparing direct cooling against optimal off-peak thermal energy storage charging.
                </CardDescription>
              </div>
              <Badge variant="outline" size="sm">
                Sample scenario (labelled)
              </Badge>
            </CardHeader>
            <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="flex flex-col gap-1">
                <Text as="span" size="xs" tone="soft">
                  Storage medium
                </Text>
                <Select
                  value={tesType}
                  onValueChange={(v) => setTesType(v as 'ice' | 'chilled_water')}
                >
                  <SelectTrigger aria-label="TES storage medium">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="ice">Ice TES (latent storage)</SelectItem>
                    <SelectItem value="chilled_water">Chilled-Water TES (sensible)</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="tes-cap" className="text-xs text-(--text-soft)">
                  TES capacity (kWh_th)
                </FieldLabel>
                <Input
                  id="tes-cap"
                  type="number"
                  min={0}
                  step="50"
                  value={tesCapacity}
                  onChange={(e) => setTesCapacity(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="chiller-qmax" className="text-xs text-(--text-soft)">
                  Chiller q_max (kW_th)
                </FieldLabel>
                <Input
                  id="chiller-qmax"
                  type="number"
                  min={20}
                  step="20"
                  value={chillerMaxKw}
                  onChange={(e) => setChillerMaxKw(e.target.value)}
                />
              </div>
              <div className="flex flex-col gap-1">
                <FieldLabel htmlFor="chiller-demand" className="text-xs text-(--text-soft)">
                  Demand charge (EUR/kW)
                </FieldLabel>
                <Input
                  id="chiller-demand"
                  type="number"
                  min={0}
                  step="1"
                  value={chillerDemandCharge}
                  onChange={(e) => setChillerDemandCharge(e.target.value)}
                />
              </div>
            </CardContent>
          </Card>

          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Total Cost Savings"
                  value={fmt(chillerResult?.delta.cost_savings_eur)}
                  unit="EUR"
                  tone="success"
                  sublabel={
                    chillerResult
                      ? `${fmt(chillerResult.delta.cost_savings_pct, 1)}% vs direct chiller`
                      : undefined
                  }
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Peak Grid Reduction"
                  value={fmt(chillerResult?.delta.peak_grid_import_reduction_kw, 1)}
                  unit="kW"
                  tone="brand"
                  sublabel={`Cooling shifted ${fmt(chillerResult?.delta.cooling_shifted_kwh_th, 0)} kWh_th`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Rated ESEER / IPLV"
                  value={
                    chillerResult
                      ? `${fmt(chillerResult.config.rated_eseer, 2)} / ${fmt(chillerResult.config.rated_iplv, 2)}`
                      : '—'
                  }
                  tone="blue"
                  sublabel={`Seasonal COP ${fmt(chillerResult?.flexible.kpis.seasonal_plant_cop, 2)}`}
                />
              </CardContent>
            </Card>
            <Card>
              <CardContent className="p-4">
                <CardStat
                  label="Energy Conservation"
                  value={chillerResult?.flexible.conservation.all_balanced ? 'Balanced' : 'Pending'}
                  tone={chillerResult?.flexible.conservation.all_balanced ? 'success' : 'warning'}
                  icon={<CheckWorkbenchIcon />}
                  sublabel={`CO₂ reduced ${fmt(chillerResult?.delta.co2_reduction_kg, 1)} kg`}
                />
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">Chiller Plant Grid Import &amp; TES State of Charge</CardTitle>
              <CardDescription>
                Off-peak TES charging shifts afternoon cooling electricity away from high-tariff hours and peak demand intervals.
              </CardDescription>
            </CardHeader>
            <CardContent>
              {loading && !chillerResult ? (
                <SkeletonChart className="h-[300px]" />
              ) : (
                <EChartsBase option={chillerChartOption} height={300} loading={loading} />
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
