'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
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
  EvChargerWorkbenchIcon,
  Field,
  FieldDescription,
  FieldLabel,
  Input,
  PageHeader,
  PeakBatteryIcon,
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
  getEnvironments,
  simulateEvDepot,
  sizeAfirBooster,
  type AfirBoosterSizingRequest,
  type AfirBoosterSizingResponse,
  type AfirCorridorTier,
  type AfirMilestoneYear,
  type Environment,
  type EvDepotSessionInput,
  type EvDepotSimulationRequest,
  type EvDepotSimulationResponse,
  type EvDepotStrategy,
} from '@/lib/api'

interface FleetPreset {
  id: string
  label: string
  description: string
  horizonSteps: number
  timestepHours: number
  defaultSiteCapKw: number
  defaultPeakShavingTargetKw?: number
  baseLoadKw: number[]
  priceEurPerKwh: number[]
  sessions: EvDepotSessionInput[]
}

interface AfirPreset {
  id: string
  label: string
  description: string
  corridorTier: AfirCorridorTier
  milestoneYear: AfirMilestoneYear
  dtHours: number
  defaultGridCapKw: number
  peakDemandChargeEurPerKw: number
  gridUpgradeCapexEurPerKw: number
  chargingDemandKw: number[]
  spotPriceEurPerKwh: number[]
  pvGenerationKw: number[]
  ldvChargersKw: number[]
  hdvChargersKw: number[]
  evaluateLdv: boolean
  evaluateHdv: boolean
}

const FLEET_PRESETS: FleetPreset[] = [
  {
    id: 'office-10x22',
    label: 'Office Fleet Depot (10×22 kW V1G/V2G)',
    description:
      'Ten 22 kW workplace chargers on a 150 kW transformer with late-afternoon tariff spikes and V2G-capable fleet EVs.',
    horizonSteps: 24,
    timestepHours: 1.0,
    defaultSiteCapKw: 150,
    defaultPeakShavingTargetKw: 105,
    baseLoadKw: [
      22, 20, 20, 20, 22, 25, 32, 42,
      54, 58, 56, 54, 52, 54, 56, 60,
      68, 72, 65, 50, 36, 28, 24, 22,
    ],
    priceEurPerKwh: [
      0.11, 0.10, 0.09, 0.09, 0.10, 0.13, 0.18, 0.23,
      0.26, 0.24, 0.19, 0.15, 0.13, 0.14, 0.18, 0.26,
      0.46, 0.52, 0.49, 0.41, 0.30, 0.16, 0.12, 0.10,
    ],
    sessions: [
      {
        session_id: 'ev-01',
        vehicle_id: 'pool-sedan-01',
        battery_capacity_kwh: 64,
        arrival_soc: 0.48,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 8,
        departure_step: 21,
      },
      {
        session_id: 'ev-02',
        vehicle_id: 'pool-sedan-02',
        battery_capacity_kwh: 64,
        arrival_soc: 0.52,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 8,
        departure_step: 22,
      },
      {
        session_id: 'ev-03',
        vehicle_id: 'pool-suv-03',
        battery_capacity_kwh: 77,
        arrival_soc: 0.35,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 8,
        departure_step: 17,
      },
      {
        session_id: 'ev-04',
        vehicle_id: 'pool-suv-04',
        battery_capacity_kwh: 77,
        arrival_soc: 0.55,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 8,
        departure_step: 22,
      },
      {
        session_id: 'ev-05',
        vehicle_id: 'service-van-05',
        battery_capacity_kwh: 82,
        arrival_soc: 0.22,
        target_soc: 0.90,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 8,
        departure_step: 16,
      },
      {
        session_id: 'ev-06',
        vehicle_id: 'service-van-06',
        battery_capacity_kwh: 82,
        arrival_soc: 0.50,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 9,
        departure_step: 23,
      },
      {
        session_id: 'ev-07',
        vehicle_id: 'commuter-07',
        battery_capacity_kwh: 58,
        arrival_soc: 0.45,
        target_soc: 0.80,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 9,
        departure_step: 21,
      },
      {
        session_id: 'ev-08',
        vehicle_id: 'commuter-08',
        battery_capacity_kwh: 58,
        arrival_soc: 0.30,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 9,
        departure_step: 22,
      },
      {
        session_id: 'ev-09',
        vehicle_id: 'courier-09',
        battery_capacity_kwh: 72,
        arrival_soc: 0.60,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 10,
        departure_step: 23,
      },
      {
        session_id: 'ev-10',
        vehicle_id: 'courier-10',
        battery_capacity_kwh: 72,
        arrival_soc: 0.50,
        target_soc: 0.85,
        v2g_min_soc: 0.25,
        p_charge_max_kw: 22,
        p_v2g_max_kw: 11,
        arrival_step: 10,
        departure_step: 24,
      },
    ],
  },
  {
    id: 'overnight-vans',
    label: 'Logistics Van Depot (8×11 kW Overnight)',
    description:
      'Eight urban delivery vans returning at evening peak under a tight 75 kW depot connection, demonstrating deadline prioritization.',
    horizonSteps: 16,
    timestepHours: 1.0,
    defaultSiteCapKw: 75,
    baseLoadKw: [28, 30, 26, 22, 18, 15, 14, 14, 14, 14, 15, 16, 18, 22, 24, 24],
    priceEurPerKwh: [
      0.44, 0.48, 0.42, 0.32, 0.20, 0.14, 0.10, 0.09,
      0.08, 0.08, 0.09, 0.11, 0.16, 0.22, 0.26, 0.28,
    ],
    sessions: [
      {
        session_id: 'van-01',
        vehicle_id: 'delivery-01',
        battery_capacity_kwh: 75,
        arrival_soc: 0.20,
        target_soc: 0.90,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 0,
        arrival_step: 0,
        departure_step: 8,
      },
      {
        session_id: 'van-02',
        vehicle_id: 'delivery-02',
        battery_capacity_kwh: 75,
        arrival_soc: 0.25,
        target_soc: 0.90,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 0,
        arrival_step: 0,
        departure_step: 9,
      },
      {
        session_id: 'van-03',
        vehicle_id: 'delivery-03',
        battery_capacity_kwh: 75,
        arrival_soc: 0.40,
        target_soc: 0.90,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 7,
        arrival_step: 0,
        departure_step: 14,
      },
      {
        session_id: 'van-04',
        vehicle_id: 'delivery-04',
        battery_capacity_kwh: 75,
        arrival_soc: 0.45,
        target_soc: 0.90,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 7,
        arrival_step: 0,
        departure_step: 15,
      },
      {
        session_id: 'van-05',
        vehicle_id: 'delivery-05',
        battery_capacity_kwh: 68,
        arrival_soc: 0.18,
        target_soc: 0.85,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 0,
        arrival_step: 1,
        departure_step: 10,
      },
      {
        session_id: 'van-06',
        vehicle_id: 'delivery-06',
        battery_capacity_kwh: 68,
        arrival_soc: 0.35,
        target_soc: 0.85,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 7,
        arrival_step: 1,
        departure_step: 15,
      },
      {
        session_id: 'van-07',
        vehicle_id: 'delivery-07',
        battery_capacity_kwh: 68,
        arrival_soc: 0.30,
        target_soc: 0.85,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 7,
        arrival_step: 2,
        departure_step: 16,
      },
      {
        session_id: 'van-08',
        vehicle_id: 'delivery-08',
        battery_capacity_kwh: 68,
        arrival_soc: 0.25,
        target_soc: 0.85,
        v2g_min_soc: 0.20,
        p_charge_max_kw: 11,
        p_v2g_max_kw: 0,
        arrival_step: 2,
        departure_step: 16,
      },
    ],
  },
]

const AFIR_PRESETS: AfirPreset[] = [
  {
    id: 'corridor-ldv-2027',
    label: 'TEN-T Core LDV Hub (600 kW Pool on 400 kW Grid)',
    description:
      'Two 300 kW DC fast chargers (600 kW nameplate) on a congested 400 kW MV feeder with an evening zero-PV peak; a 200 kW BESS booster eliminates shortages and unlocks 2027 AFIR pool compliance.',
    corridorTier: 'ten_t_core',
    milestoneYear: 2027,
    dtHours: 1.0,
    defaultGridCapKw: 400,
    peakDemandChargeEurPerKw: 12,
    gridUpgradeCapexEurPerKw: 500,
    chargingDemandKw: [
      80, 65, 55, 55, 75, 130, 220, 340,
      460, 520, 480, 400, 340, 380, 460, 520,
      540, 560, 600, 380, 220, 140, 100, 80,
    ],
    spotPriceEurPerKwh: [
      0.09, 0.08, 0.07, 0.07, 0.09, 0.13, 0.18, 0.23,
      0.29, 0.33, 0.25, 0.18, 0.14, 0.16, 0.23, 0.34,
      0.39, 0.36, 0.32, 0.24, 0.18, 0.13, 0.11, 0.09,
    ],
    pvGenerationKw: [
      0, 0, 0, 0, 0, 5, 20, 45,
      75, 105, 125, 135, 135, 125, 105, 75,
      40, 15, 0, 0, 0, 0, 0, 0,
    ],
    ldvChargersKw: [300, 300],
    hdvChargersKw: [],
    evaluateLdv: true,
    evaluateHdv: false,
  },
  {
    id: 'corridor-mixed-2030',
    label: 'TEN-T Core Mixed LDV + HDV Hub (4,200 kW Pool on 3,000 kW Grid)',
    description:
      'Corridor plaza with 2×300 kW LDV bays and 4×900 kW HDV bays (4,200 kW nameplate) on a 3,000 kW MV/HV connection; a 1,200 kW BESS booster meets the evening zero-PV peak and unlocks 2030 AFIR compliance.',
    corridorTier: 'ten_t_core',
    milestoneYear: 2030,
    dtHours: 1.0,
    defaultGridCapKw: 3000,
    peakDemandChargeEurPerKw: 15,
    gridUpgradeCapexEurPerKw: 600,
    chargingDemandKw: [
      450, 400, 380, 420, 620, 980, 1550, 2250,
      2950, 3450, 3100, 2550, 2100, 2350, 2900, 3300,
      3400, 3600, 4200, 2400, 1500, 1000, 700, 500,
    ],
    spotPriceEurPerKwh: [
      0.09, 0.08, 0.07, 0.07, 0.09, 0.13, 0.18, 0.23,
      0.29, 0.33, 0.25, 0.18, 0.14, 0.16, 0.23, 0.34,
      0.39, 0.36, 0.32, 0.24, 0.18, 0.13, 0.11, 0.09,
    ],
    pvGenerationKw: [
      0, 0, 0, 0, 0, 20, 80, 180,
      280, 360, 420, 450, 440, 400, 340, 240,
      120, 40, 0, 0, 0, 0, 0, 0,
    ],
    ldvChargersKw: [300, 300],
    hdvChargersKw: [900, 900, 900, 900],
    evaluateLdv: true,
    evaluateHdv: true,
  },
]

function formatNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatEur(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const sign = value < 0 ? '-' : ''
  return `${sign}€${Math.abs(value).toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`
}

function formatPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${value.toFixed(digits)}%`
}

export function EvDepotWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken

  const [activeTab, setActiveTab] = useState<'fleet' | 'afir'>('fleet')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [envLoadError, setEnvLoadError] = useState<string | null>(null)

  // Fleet Smart-Charging & V2G state
  const [fleetPresetId, setFleetPresetId] = useState<string>(FLEET_PRESETS[0].id)
  const [strategy, setStrategy] = useState<EvDepotStrategy>('price_v2g')
  const [v2gEnabled, setV2gEnabled] = useState<boolean>(true)
  const [siteCapInput, setSiteCapInput] = useState<string>(
    String(FLEET_PRESETS[0].defaultSiteCapKw),
  )
  const [v2gDegInput, setV2gDegInput] = useState<string>('0.02')
  const [fleetLoading, setFleetLoading] = useState<boolean>(false)
  const [fleetError, setFleetError] = useState<string | null>(null)
  const [fleetResult, setFleetResult] = useState<EvDepotSimulationResponse | null>(null)

  // AFIR BESS Booster state
  const [afirPresetId, setAfirPresetId] = useState<string>(AFIR_PRESETS[0].id)
  const [corridorTier, setCorridorTier] = useState<AfirCorridorTier>(
    AFIR_PRESETS[0].corridorTier,
  )
  const [milestoneYear, setMilestoneYear] = useState<AfirMilestoneYear>(
    AFIR_PRESETS[0].milestoneYear,
  )
  const [autoSizeBess, setAutoSizeBess] = useState<boolean>(true)
  const [gridCapInput, setGridCapInput] = useState<string>(
    String(AFIR_PRESETS[0].defaultGridCapKw),
  )
  const [peakChargeInput, setPeakChargeInput] = useState<string>(
    String(AFIR_PRESETS[0].peakDemandChargeEurPerKw),
  )
  const [upgradeCapexInput, setUpgradeCapexInput] = useState<string>(
    String(AFIR_PRESETS[0].gridUpgradeCapexEurPerKw),
  )
  const [afirLoading, setAfirLoading] = useState<boolean>(false)
  const [afirError, setAfirError] = useState<string | null>(null)
  const [afirResult, setAfirResult] = useState<AfirBoosterSizingResponse | null>(null)

  const currentFleetPreset = useMemo(
    () => FLEET_PRESETS.find((p) => p.id === fleetPresetId) ?? FLEET_PRESETS[0],
    [fleetPresetId],
  )
  const currentAfirPreset = useMemo(
    () => AFIR_PRESETS.find((p) => p.id === afirPresetId) ?? AFIR_PRESETS[0],
    [afirPresetId],
  )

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

  const handleFleetPresetChange = useCallback((nextId: string) => {
    setFleetPresetId(nextId)
    const found = FLEET_PRESETS.find((p) => p.id === nextId)
    if (found) {
      setSiteCapInput(String(found.defaultSiteCapKw))
    }
  }, [])

  const handleAfirPresetChange = useCallback((nextId: string) => {
    setAfirPresetId(nextId)
    const found = AFIR_PRESETS.find((p) => p.id === nextId)
    if (found) {
      setCorridorTier(found.corridorTier)
      setMilestoneYear(found.milestoneYear)
      setGridCapInput(String(found.defaultGridCapKw))
      setPeakChargeInput(String(found.peakDemandChargeEurPerKw))
      setUpgradeCapexInput(String(found.gridUpgradeCapexEurPerKw))
    }
  }, [])

  const runFleetSimulation = useCallback(async () => {
    if (!token) return
    setFleetLoading(true)
    setFleetError(null)
    try {
      const parsedCap = Number(siteCapInput)
      const parsedDeg = Number(v2gDegInput)
      const envId = selectedEnvId !== 'none' ? Number(selectedEnvId) : null

      const payload: EvDepotSimulationRequest = {
        environment_id: envId,
        horizon_steps: currentFleetPreset.horizonSteps,
        timestep_hours: currentFleetPreset.timestepHours,
        strategy,
        v2g_enabled: strategy === 'price_v2g' ? v2gEnabled : false,
        p_site_max_kw:
          siteCapInput.trim().length > 0 && Number.isFinite(parsedCap) && parsedCap >= 0
            ? parsedCap
            : null,
        base_load_kw: currentFleetPreset.baseLoadKw,
        price_eur_per_kwh: currentFleetPreset.priceEurPerKwh,
        v2g_degradation_cost_eur_per_kwh:
          Number.isFinite(parsedDeg) && parsedDeg >= 0 ? parsedDeg : 0.0,
        peak_shaving_target_kw:
          currentFleetPreset.defaultPeakShavingTargetKw ?? null,
        sessions: currentFleetPreset.sessions,
      }

      const res = await simulateEvDepot(token, payload)
      setFleetResult(res)
    } catch (err: unknown) {
      setFleetError(
        err instanceof Error ? err.message : 'EV fleet depot simulation failed',
      )
    } finally {
      setFleetLoading(false)
    }
  }, [
    token,
    selectedEnvId,
    currentFleetPreset,
    strategy,
    v2gEnabled,
    siteCapInput,
    v2gDegInput,
  ])

  const runAfirSizing = useCallback(async () => {
    if (!token) return
    setAfirLoading(true)
    setAfirError(null)
    try {
      const parsedGridCap = Number(gridCapInput)
      const parsedPeakCharge = Number(peakChargeInput)
      const parsedUpgradeCapex = Number(upgradeCapexInput)
      const envId = selectedEnvId !== 'none' ? Number(selectedEnvId) : null

      const payload: AfirBoosterSizingRequest = {
        environment_id: envId,
        charging_demand_kw: currentAfirPreset.chargingDemandKw,
        dt_hours: currentAfirPreset.dtHours,
        grid_import_cap_kw:
          gridCapInput.trim().length > 0 &&
          Number.isFinite(parsedGridCap) &&
          parsedGridCap >= 0
            ? parsedGridCap
            : null,
        spot_price_eur_per_kwh: currentAfirPreset.spotPriceEurPerKwh,
        pv_generation_kw: currentAfirPreset.pvGenerationKw,
        peak_demand_charge_eur_per_kw:
          Number.isFinite(parsedPeakCharge) && parsedPeakCharge >= 0
            ? parsedPeakCharge
            : 0,
        grid_upgrade_capex_eur_per_kw:
          Number.isFinite(parsedUpgradeCapex) && parsedUpgradeCapex >= 0
            ? parsedUpgradeCapex
            : 0,
        auto_size_bess: autoSizeBess,
        bess_capacity_kwh: autoSizeBess ? null : 600,
        bess_power_kw: autoSizeBess ? null : 250,
        corridor_tier: corridorTier,
        milestone_year: milestoneYear,
        ldv_chargers_kw: currentAfirPreset.ldvChargersKw,
        hdv_chargers_kw: currentAfirPreset.hdvChargersKw,
        evaluate_ldv: currentAfirPreset.evaluateLdv,
        evaluate_hdv: currentAfirPreset.evaluateHdv,
        include_timeseries: true,
      }

      const res = await sizeAfirBooster(token, payload)
      setAfirResult(res)
    } catch (err: unknown) {
      setAfirError(
        err instanceof Error ? err.message : 'AFIR BESS booster sizing failed',
      )
    } finally {
      setAfirLoading(false)
    }
  }, [
    token,
    selectedEnvId,
    currentAfirPreset,
    corridorTier,
    milestoneYear,
    autoSizeBess,
    gridCapInput,
    peakChargeInput,
    upgradeCapexInput,
  ])

  const fleetChartOption = useMemo<EChartsOption>(() => {
    if (!fleetResult) return {}
    const labels = Array.from(
      { length: fleetResult.horizon_steps },
      (_, idx) => `Step ${idx}`,
    )
    const v2gNeg = fleetResult.smart.p_fleet_discharge_kw.map((v) =>
      v > 0 ? -Number(v.toFixed(2)) : 0,
    )
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, type: 'scroll' },
      grid: { top: 24, left: 56, right: 60, bottom: 48 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'Power (kW)' },
        { type: 'value', name: 'Tariff (€/kWh)', position: 'right' },
      ],
      series: [
        {
          name: 'Uncontrolled Baseline Site Load (kW)',
          type: 'line',
          lineStyle: { type: 'dashed', width: 2 },
          showSymbol: false,
          data: fleetResult.baseline.p_total_site_kw.map((v) => Number(v.toFixed(2))),
        },
        {
          name: `Smart ${fleetResult.smart_strategy.toUpperCase()} Site Load (kW)`,
          type: 'line',
          lineStyle: { width: 2.5 },
          areaStyle: { opacity: 0.14 },
          showSymbol: false,
          data: fleetResult.smart.p_total_site_kw.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'Transformer Cap (kW)',
          type: 'line',
          lineStyle: { type: 'dotted', width: 2 },
          showSymbol: false,
          data: fleetResult.p_site_max_kw.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'V2G Discharge (-kW)',
          type: 'bar',
          barMaxWidth: 16,
          data: v2gNeg,
        },
        {
          name: 'Import Tariff (€/kWh)',
          type: 'line',
          step: 'end',
          yAxisIndex: 1,
          showSymbol: false,
          lineStyle: { width: 1.5, type: 'dashed' },
          data: fleetResult.price_eur_per_kwh.map((v) => Number(v.toFixed(3))),
        },
      ],
    }
  }, [fleetResult])

  const sortedSessions = useMemo(() => {
    if (!fleetResult) return []
    return [...fleetResult.smart.session_results].sort((a, b) => {
      if (a.target_met !== b.target_met) return a.target_met ? 1 : -1
      return b.unserved_energy_kwh - a.unserved_energy_kwh
    })
  }, [fleetResult])

  const afirChartOption = useMemo<EChartsOption>(() => {
    if (!afirResult) return {}
    const labels = Array.from(
      { length: afirResult.horizon_steps },
      (_, idx) => `H${String(idx).padStart(2, '0')}`,
    )
    const ts = afirResult.bess_dispatch?.timeseries
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, type: 'scroll' },
      grid: { top: 24, left: 60, right: 56, bottom: 48 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: 'Power (kW)' },
        { type: 'value', name: 'BESS SoC (%)', min: 0, max: 100, position: 'right' },
      ],
      series: [
        {
          name: 'Unconstrained Charging Demand (kW)',
          type: 'line',
          lineStyle: { type: 'dashed', width: 2 },
          showSymbol: false,
          data: afirResult.charging_demand_kw.map((v) => Number(v.toFixed(1))),
        },
        {
          name: 'Grid Import Cap (kW)',
          type: 'line',
          lineStyle: { type: 'dotted', width: 2 },
          showSymbol: false,
          data: afirResult.grid_import_cap_kw.map((v) => Number(v.toFixed(1))),
        },
        ...(ts
          ? [
              {
                name: 'Grid Import w/ Booster (kW)',
                type: 'line' as const,
                lineStyle: { width: 2.5 },
                areaStyle: { opacity: 0.12 },
                showSymbol: false,
                data: ts.grid_import_kw.map((v) => Number(v.toFixed(1))),
              },
              {
                name: 'BESS Booster Discharge (kW)',
                type: 'bar' as const,
                stack: 'bess',
                barMaxWidth: 18,
                data: ts.bess_discharge_kw.map((v) => Number(v.toFixed(1))),
              },
              {
                name: 'BESS Recharge (-kW)',
                type: 'bar' as const,
                stack: 'bess',
                barMaxWidth: 18,
                data: ts.bess_charge_kw.map((v) => (v > 0 ? -Number(v.toFixed(1)) : 0)),
              },
              {
                name: 'BESS SoC (%)',
                type: 'line' as const,
                yAxisIndex: 1,
                showSymbol: false,
                lineStyle: { width: 1.5 },
                data: ts.soc_fraction
                  .slice(0, afirResult.horizon_steps)
                  .map((v) => Number((v * 100).toFixed(1))),
              },
            ]
          : []),
      ],
    }
  }, [afirResult])

  const activeHydration =
    activeTab === 'fleet' ? fleetResult?.hydration : afirResult?.hydration

  const unmetCount = useMemo(
    () => sortedSessions.filter((s) => !s.target_met).length,
    [sortedSessions],
  )

  return (
    <DashboardPageShell
      header={
        <PageHeader
          eyebrow="EV Fleet & Corridor Planning"
          icon={<EvChargerWorkbenchIcon />}
          title="EV Fleet Depot & AFIR BESS Booster Workbench"
          description="Simulate uncontrolled charging baselines against V1G/V2G smart depot scheduling under transformer limits, and size co-located BESS boosters for EU AFIR (2023/1804) charging hubs."
          badge={
            <Badge variant="info" size="sm">
              Simulation &amp; Planning Only
            </Badge>
          }
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-64">
                <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                  <SelectTrigger aria-label="Select environment for DB hydration">
                    <SelectValue placeholder="Environment hydration" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">Standalone (no DB environment)</SelectItem>
                    {environments.map((env) => (
                      <SelectItem key={env.id} value={String(env.id)}>
                        {env.name} ({env.country})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Badge variant="warning" size="sm">
                Sample scenario (labelled)
              </Badge>
            </div>
          }
        >
          {activeHydration && (
            <div className="flex flex-wrap items-center gap-2">
              <Badge
                variant={
                  activeHydration.data_source === 'user_input' ? 'neutral' : 'brand'
                }
                size="sm"
              >
                Source: {activeHydration.data_source}
              </Badge>
              {activeHydration.environment_name && (
                <Badge variant="outline" size="sm">
                  Env: {activeHydration.environment_name}
                </Badge>
              )}
              {activeHydration.ev_charger_count > 0 && (
                <Badge variant="electric_demand" size="sm">
                  {activeHydration.ev_charger_count} EV chargers (
                  {formatNum(activeHydration.ev_charger_total_kw, 0)} kW)
                </Badge>
              )}
              {activeHydration.lec_transformer_capacity_kw !== null && (
                <Badge variant="info" size="sm">
                  LEC Cap: {formatNum(activeHydration.lec_transformer_capacity_kw, 0)} kW
                </Badge>
              )}
              {activeHydration.hydration_notes.map((note, idx) => (
                <Text key={idx} size="xs" tone="soft">
                  {note}
                </Text>
              ))}
            </div>
          )}
        </PageHeader>
      }
    >
      {status === 'unauthenticated' && (
        <Alert variant="warning">
          <AlertTitle>Sign in required</AlertTitle>
          <AlertDescription>
            Sign in with your account to run EV depot simulations and hydrate assets from your
            environments.
          </AlertDescription>
        </Alert>
      )}

      {envLoadError && (
        <Alert variant="warning">
          <AlertTitle>Environment list unavailable</AlertTitle>
          <AlertDescription>{envLoadError}</AlertDescription>
        </Alert>
      )}

      <Tabs
        value={activeTab}
        onValueChange={(val) => setActiveTab(val === 'afir' ? 'afir' : 'fleet')}
      >
        <TabsList>
          <TabsTrigger value="fleet">Fleet Smart-Charging &amp; V2G</TabsTrigger>
          <TabsTrigger value="afir">AFIR Hub &amp; BESS Booster Sizing</TabsTrigger>
        </TabsList>

        {/* ── Tab 1: Fleet Smart-Charging & V2G ───────────────────────────── */}
        <TabsContent value="fleet" className="space-y-4">
          <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Depot Scheduling Configuration</CardTitle>
                  <CardDescription>
                    Compare an uncontrolled charge-on-arrival baseline against V1G smart charging
                    and bidirectional V2G discharge.
                  </CardDescription>
                </div>
                <Badge variant="warning" size="sm">
                  Sample preset
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
                <Field>
                  <FieldLabel htmlFor="fleet-preset-select">Sample Scenario Preset</FieldLabel>
                  <Select value={fleetPresetId} onValueChange={handleFleetPresetChange}>
                    <SelectTrigger id="fleet-preset-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {FLEET_PRESETS.map((preset) => (
                        <SelectItem key={preset.id} value={preset.id}>
                          [Sample] {preset.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FieldDescription>{currentFleetPreset.description}</FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor="fleet-strategy-select">Scheduling Strategy</FieldLabel>
                  <Select
                    value={strategy}
                    onValueChange={(v) => setStrategy(v as EvDepotStrategy)}
                  >
                    <SelectTrigger id="fleet-strategy-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="price_v2g">
                        Price-Aware Valley Fill / V2G (price_v2g)
                      </SelectItem>
                      <SelectItem value="edf">Earliest Deadline First (edf)</SelectItem>
                      <SelectItem value="llf">Least Laxity First (llf)</SelectItem>
                    </SelectContent>
                  </Select>
                  <FieldDescription>
                    Baseline always runs uncontrolled charge-on-arrival (V2G off).
                  </FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor="fleet-site-cap">
                    Site Transformer Cap (kW)
                  </FieldLabel>
                  <Input
                    id="fleet-site-cap"
                    type="number"
                    min={0}
                    step={5}
                    value={siteCapInput}
                    onChange={(e) => setSiteCapInput(e.target.value)}
                    placeholder={
                      selectedEnvId !== 'none'
                        ? 'Leave blank to hydrate from LEC'
                        : 'e.g. 130'
                    }
                  />
                  <FieldDescription>
                    Leave blank with an environment selected to hydrate LEC transformer kW.
                  </FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor="fleet-v2g-deg">
                    V2G Degradation Cost (€/kWh)
                  </FieldLabel>
                  <Input
                    id="fleet-v2g-deg"
                    type="number"
                    min={0}
                    step={0.01}
                    value={v2gDegInput}
                    onChange={(e) => setV2gDegInput(e.target.value)}
                  />
                  <FieldDescription>
                    Minimum arbitrage spread required before dispatching V2G export.
                  </FieldDescription>
                </Field>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 border-t border-(--border-subtle) pt-4">
                <Switch
                  checked={strategy === 'price_v2g' ? v2gEnabled : false}
                  disabled={strategy !== 'price_v2g'}
                  onCheckedChange={setV2gEnabled}
                  label="Enable V2G bidirectional discharge (ISO 15118-20 BPT)"
                />
                <Button
                  type="button"
                  onClick={runFleetSimulation}
                  disabled={!token || fleetLoading}
                >
                  {fleetLoading ? 'Running simulation…' : 'Run V1G/V2G simulation'}
                </Button>
              </div>

              {fleetError && (
                <Alert variant="danger">
                  <AlertTitle>Simulation error</AlertTitle>
                  <AlertDescription>{fleetError}</AlertDescription>
                </Alert>
              )}
            </CardContent>
          </Card>

          {fleetResult ? (
            <>
              <Card
                rounded="xl"
                className="overflow-hidden border-(--border-default) bg-(--surface-bg) shadow-none"
              >
                <div className="grid min-w-0 grid-cols-2 gap-px lg:grid-cols-4 [&>*]:shadow-[1px_0_0_var(--border-subtle),0_1px_0_var(--border-subtle)]">
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="Peak Site Load Reduction"
                      value={formatNum(fleetResult.comparison.peak_reduction_kw, 1)}
                      unit="kW"
                      delta={`${formatPct(fleetResult.comparison.peak_reduction_pct, 1)} vs uncontrolled`}
                      sublabel={`Baseline ${formatNum(fleetResult.baseline.peak_total_site_load_kw, 1)} → Smart ${formatNum(fleetResult.smart.peak_total_site_load_kw, 1)} kW`}
                      tone={fleetResult.comparison.peak_reduction_kw > 0 ? 'success' : 'default'}
                    />
                  </div>
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="Net Charging Cost Savings"
                      value={formatEur(fleetResult.comparison.cost_savings_eur, 2)}
                      delta={`${formatPct(fleetResult.comparison.cost_savings_pct, 1)} vs baseline`}
                      sublabel={`Baseline ${formatEur(fleetResult.baseline.net_charging_cost_eur, 2)} → Smart ${formatEur(fleetResult.smart.net_charging_cost_eur, 2)}`}
                      tone={fleetResult.comparison.cost_savings_eur > 0 ? 'success' : 'default'}
                    />
                  </div>
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="Departure SoC Fulfillment"
                      value={formatPct(fleetResult.smart.departure_fulfillment_rate * 100, 1)}
                      delta={`${fleetResult.comparison.fulfillment_gain_pct >= 0 ? '+' : ''}${formatPct(fleetResult.comparison.fulfillment_gain_pct, 1)} gain`}
                      sublabel={`${fleetResult.smart.fully_charged_sessions}/${fleetResult.smart.total_sessions} targets met (${formatNum(fleetResult.comparison.unserved_energy_reduction_kwh, 1)} kWh unserved avoided)`}
                      tone={unmetCount === 0 ? 'success' : 'warning'}
                    />
                  </div>
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="V2G Export & Verification"
                      value={formatNum(fleetResult.smart.total_v2g_discharge_kwh, 1)}
                      unit="kWh"
                      sublabel={`V2G revenue ${formatEur(fleetResult.smart.v2g_revenue_eur, 2)} · OCPP periods: ${fleetResult.smart.charging_schedule_periods.length}`}
                      tone={fleetResult.energy_reconciled ? 'success' : 'danger'}
                    />
                  </div>
                </div>
              </Card>

              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  variant={fleetResult.energy_reconciled ? 'success' : 'danger'}
                  size="sm"
                >
                  {fleetResult.energy_reconciled
                    ? 'Energy conservation reconciled'
                    : 'Energy balance mismatch'}
                </Badge>
                <Badge
                  variant={fleetResult.site_cap_respected ? 'success' : 'danger'}
                  size="sm"
                >
                  {fleetResult.site_cap_respected
                    ? 'Transformer cap respected'
                    : 'Site cap exceeded'}
                </Badge>
                <Badge
                  variant={fleetResult.smart.v2g_floor_respected ? 'success' : 'warning'}
                  size="sm"
                >
                  {fleetResult.smart.v2g_floor_respected
                    ? 'V2G mobility reserve protected'
                    : 'V2G reserve warning'}
                </Badge>
              </div>

              <ChartCard
                title="Depot Power Profile: Uncontrolled Baseline vs Smart V1G/V2G"
                description="Total site load (building base load + EV fleet net power) against transformer capacity limit and electricity tariff."
                height={360}
              >
                <EChartsBase option={fleetChartOption} height={360} />
              </ChartCard>

              <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>Per-Session Departure SoC Fulfillment</CardTitle>
                      <CardDescription>
                        Any sessions with unmet departure SoC targets are prioritized at the top of
                        the table.
                      </CardDescription>
                    </div>
                    <Badge variant={unmetCount > 0 ? 'danger' : 'success'} size="sm">
                      {unmetCount === 0
                        ? 'All departure targets met'
                        : `${unmetCount} session(s) below target SoC`}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Session</TableHead>
                        <TableHead>Window</TableHead>
                        <TableHead>Arrival SoC</TableHead>
                        <TableHead>Target SoC</TableHead>
                        <TableHead>Departure SoC</TableHead>
                        <TableHead>Grid Charge</TableHead>
                        <TableHead>V2G Export</TableHead>
                        <TableHead>Net Cost</TableHead>
                        <TableHead>Status</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {sortedSessions.map((s) => (
                        <TableRow key={s.session_id}>
                          <TableCell className="font-medium">
                            {s.session_id}
                            <Text as="span" size="xs" tone="soft" className="ml-1.5">
                              ({s.vehicle_id})
                            </Text>
                          </TableCell>
                          <TableCell>
                            Step {s.arrival_step} → {s.departure_step}
                          </TableCell>
                          <TableCell>{formatPct(s.arrival_soc * 100, 0)}</TableCell>
                          <TableCell>{formatPct(s.target_soc * 100, 0)}</TableCell>
                          <TableCell className="font-medium">
                            {formatPct(s.departure_soc * 100, 1)}
                          </TableCell>
                          <TableCell>{formatNum(s.grid_charge_kwh, 1)} kWh</TableCell>
                          <TableCell>{formatNum(s.v2g_discharge_kwh, 1)} kWh</TableCell>
                          <TableCell>{formatEur(s.net_cost_eur, 2)}</TableCell>
                          <TableCell>
                            {s.target_met ? (
                              <Badge variant="success" size="sm">
                                Target met
                              </Badge>
                            ) : (
                              <Badge variant="danger" size="sm">
                                Short -{formatNum(s.unserved_energy_kwh, 1)} kWh
                              </Badge>
                            )}
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          ) : (
            <EmptyState
              variant="dashed"
              icon={<EvChargerWorkbenchIcon className="size-6" />}
              title="Run a fleet depot simulation"
              description="Select an environment or labelled sample preset above and click Run V1G/V2G simulation to compare uncontrolled vs smart charging."
            />
          )}
        </TabsContent>

        {/* ── Tab 2: AFIR Hub & BESS Booster Sizing ───────────────────────── */}
        <TabsContent value="afir" className="space-y-4">
          <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>EU AFIR (2023/1804) Hub &amp; BESS Booster Sizing</CardTitle>
                  <CardDescription>
                    Evaluate TEN-T corridor pool compliance and compute the exact minimum BESS
                    booster to eliminate grid-constrained charging shortages and defer feeder
                    upgrades.
                  </CardDescription>
                </div>
                <Badge variant="warning" size="sm">
                  Sample preset
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
                <Field>
                  <FieldLabel htmlFor="afir-preset-select">Sample Corridor Preset</FieldLabel>
                  <Select value={afirPresetId} onValueChange={handleAfirPresetChange}>
                    <SelectTrigger id="afir-preset-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {AFIR_PRESETS.map((preset) => (
                        <SelectItem key={preset.id} value={preset.id}>
                          [Sample] {preset.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <FieldDescription>{currentAfirPreset.description}</FieldDescription>
                </Field>

                <Field>
                  <FieldLabel htmlFor="afir-corridor-select">TEN-T Corridor Tier</FieldLabel>
                  <Select
                    value={corridorTier}
                    onValueChange={(v) => setCorridorTier(v as AfirCorridorTier)}
                  >
                    <SelectTrigger id="afir-corridor-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="ten_t_core">TEN-T Core Network</SelectItem>
                      <SelectItem value="ten_t_comprehensive">
                        TEN-T Comprehensive Network
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="afir-milestone-select">AFIR Milestone Year</FieldLabel>
                  <Select
                    value={String(milestoneYear)}
                    onValueChange={(v) =>
                      setMilestoneYear(Number(v) as AfirMilestoneYear)
                    }
                  >
                    <SelectTrigger id="afir-milestone-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="2025">2025 Milestone</SelectItem>
                      <SelectItem value="2027">2027 Milestone</SelectItem>
                      <SelectItem value="2030">2030 Milestone</SelectItem>
                      <SelectItem value="2035">2035 Milestone</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Field>
                  <FieldLabel htmlFor="afir-grid-cap">Grid Import Cap (kW)</FieldLabel>
                  <Input
                    id="afir-grid-cap"
                    type="number"
                    min={0}
                    step={50}
                    value={gridCapInput}
                    onChange={(e) => setGridCapInput(e.target.value)}
                    placeholder={
                      selectedEnvId !== 'none'
                        ? 'Leave blank to hydrate from LEC'
                        : 'e.g. 400'
                    }
                  />
                </Field>

                <Field>
                  <FieldLabel htmlFor="afir-peak-charge">
                    Peak Demand Charge (€/kW)
                  </FieldLabel>
                  <Input
                    id="afir-peak-charge"
                    type="number"
                    min={0}
                    step={1}
                    value={peakChargeInput}
                    onChange={(e) => setPeakChargeInput(e.target.value)}
                  />
                </Field>

                <Field>
                  <FieldLabel htmlFor="afir-upgrade-capex">
                    Avoided Grid Upgrade CAPEX (€/kW)
                  </FieldLabel>
                  <Input
                    id="afir-upgrade-capex"
                    type="number"
                    min={0}
                    step={50}
                    value={upgradeCapexInput}
                    onChange={(e) => setUpgradeCapexInput(e.target.value)}
                  />
                </Field>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-4 border-t border-(--border-subtle) pt-4">
                <Switch
                  checked={autoSizeBess}
                  onCheckedChange={setAutoSizeBess}
                  label="Auto-size minimum BESS booster (binary search for zero unserved charging)"
                />
                <Button
                  type="button"
                  onClick={runAfirSizing}
                  disabled={!token || afirLoading}
                >
                  {afirLoading ? 'Sizing booster…' : 'Run AFIR booster sizing'}
                </Button>
              </div>

              {afirError && (
                <Alert variant="danger">
                  <AlertTitle>AFIR sizing error</AlertTitle>
                  <AlertDescription>{afirError}</AlertDescription>
                </Alert>
              )}
            </CardContent>
          </Card>

          {afirResult ? (
            <>
              <Card
                rounded="xl"
                className="overflow-hidden border-(--border-default) bg-(--surface-bg) shadow-none"
              >
                <div className="grid min-w-0 grid-cols-2 gap-px lg:grid-cols-4 [&>*]:shadow-[1px_0_0_var(--border-subtle),0_1px_0_var(--border-subtle)]">
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="Unserved Energy Avoided"
                      value={formatNum(
                        afirResult.baseline_delta.unserved_energy_avoided_kwh,
                        1,
                      )}
                      unit="kWh"
                      sublabel={`Grid-only ${formatNum(afirResult.baseline_delta.grid_only_unserved_kwh, 1)} → Booster ${formatNum(afirResult.baseline_delta.booster_unserved_kwh, 1)} kWh`}
                      tone={
                        afirResult.baseline_delta.booster_unserved_kwh <= 1e-6
                          ? 'success'
                          : 'warning'
                      }
                    />
                  </div>
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="Minimum BESS Booster"
                      value={
                        afirResult.bess_sizing?.feasible
                          ? `${formatNum(afirResult.bess_sizing.min_bess_power_kw, 0)} kW`
                          : 'Fixed / N/A'
                      }
                      sublabel={
                        afirResult.bess_sizing?.min_bess_capacity_kwh != null
                          ? `${formatNum(afirResult.bess_sizing.min_bess_capacity_kwh, 0)} kWh (${formatNum(afirResult.bess_sizing.duration_hours, 2)} h)`
                          : 'Fixed BESS evaluation mode'
                      }
                      tone={afirResult.bess_sizing?.feasible === false ? 'danger' : 'success'}
                    />
                  </div>
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="Grid Upgrade Deferred"
                      value={formatNum(afirResult.baseline_delta.avoided_grid_upgrade_kw, 0)}
                      unit="kW"
                      sublabel={`Avoided upgrade PV: ${formatEur(afirResult.baseline_delta.avoided_grid_upgrade_pv_eur, 0)}`}
                      tone={
                        afirResult.baseline_delta.avoided_grid_upgrade_kw > 0
                          ? 'success'
                          : 'default'
                      }
                    />
                  </div>
                  <div className="px-4 py-3.5">
                    <CardStat
                      label="Booster NPV & Simple Payback"
                      value={formatEur(afirResult.baseline_delta.total_npv_eur, 0)}
                      sublabel={
                        afirResult.baseline_delta.simple_payback_years !== null
                          ? `Payback ${formatNum(afirResult.baseline_delta.simple_payback_years, 1)} yrs · Op savings ${formatEur(afirResult.baseline_delta.annual_operational_savings_eur, 0)}/yr`
                          : `BESS CAPEX ${formatEur(afirResult.baseline_delta.bess_capex_eur, 0)}`
                      }
                      tone={afirResult.baseline_delta.total_npv_eur >= 0 ? 'success' : 'warning'}
                    />
                  </div>
                </div>
              </Card>

              <ChartCard
                title="Grid Cap vs Charging Demand & BESS Booster Dispatch"
                description="Optimal booster discharge shaves peak charging demand above the MV grid connection limit and recharges during low-price hours."
                height={360}
              >
                <EChartsBase option={afirChartOption} height={360} />
              </ChartCard>

              <Card rounded="xl" className="border-(--border-default) bg-(--surface-bg) shadow-none">
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>
                        EU AFIR (2023/1804) Compliance Checklist ({afirResult.baseline_delta.milestone_year})
                      </CardTitle>
                      <CardDescription>
                        Comparison of simultaneous hub power pool compliance without vs with the
                        co-located BESS booster across 2025, 2027, 2030, and 2035 milestones.
                      </CardDescription>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge
                        variant={
                          afirResult.baseline_delta.afir_compliant_without_booster
                            ? 'success'
                            : 'danger'
                        }
                        size="sm"
                      >
                        Grid-only:{' '}
                        {afirResult.baseline_delta.afir_compliant_without_booster
                          ? 'Compliant'
                          : 'Non-compliant'}
                      </Badge>
                      <Badge
                        variant={
                          afirResult.baseline_delta.afir_compliant_with_booster
                            ? 'success'
                            : 'warning'
                        }
                        size="sm"
                      >
                        With Booster:{' '}
                        {afirResult.baseline_delta.afir_compliant_with_booster
                          ? 'Compliant'
                          : 'Gap remains'}
                      </Badge>
                      {afirResult.baseline_delta.afir_unlocked_by_booster && (
                        <Badge variant="brand" size="sm">
                          Compliance unlocked by BESS booster
                        </Badge>
                      )}
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="flex flex-wrap items-center gap-2">
                    {afirResult.afir_compliance_with_booster.milestone_roadmap.map((item) => (
                      <Badge
                        key={item.milestone_year}
                        variant={item.overall_compliant ? 'success' : 'warning'}
                        size="md"
                      >
                        {item.milestone_year}:{' '}
                        {item.overall_compliant
                          ? 'Pass'
                          : `Deficit ${formatNum(item.hub_power_ceiling_deficit_kw, 0)} kW`}
                      </Badge>
                    ))}
                  </div>

                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>AFIR Article</TableHead>
                        <TableHead>Class</TableHead>
                        <TableHead>Installed / Required Pool</TableHead>
                        <TableHead>Effective Pool (w/ Booster)</TableHead>
                        <TableHead>High-Power Points</TableHead>
                        <TableHead>Status</TableHead>
                        <TableHead>Recommendation</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {afirResult.afir_compliance_with_booster.rules.map((rule) => (
                        <TableRow key={rule.rule_id}>
                          <TableCell className="font-medium">{rule.article}</TableCell>
                          <TableCell>{rule.vehicle_class.toUpperCase()}</TableCell>
                          <TableCell>
                            {formatNum(rule.installed_pool_kw, 0)} /{' '}
                            {formatNum(rule.required_pool_kw, 0)} kW
                          </TableCell>
                          <TableCell>{formatNum(rule.effective_pool_kw, 0)} kW</TableCell>
                          <TableCell>
                            {rule.installed_high_power_points} / {rule.required_high_power_points}{' '}
                            (&ge;{formatNum(rule.min_point_kw, 0)} kW)
                          </TableCell>
                          <TableCell>
                            <Badge variant={rule.compliant ? 'success' : 'danger'} size="sm">
                              {rule.compliant ? 'Compliant' : 'Deficit'}
                            </Badge>
                          </TableCell>
                          <TableCell>{rule.upgrade_recommendation.summary}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          ) : (
            <EmptyState
              variant="dashed"
              icon={<PeakBatteryIcon className="size-6" />}
              title="Size an AFIR charging hub BESS booster"
              description="Configure the TEN-T corridor tier, milestone year, and grid import cap above, then click Run AFIR booster sizing."
            />
          )}
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
