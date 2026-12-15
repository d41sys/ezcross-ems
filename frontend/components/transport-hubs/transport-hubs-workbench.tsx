'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardStat,
  CardTitle,
  ChartCard,
  EvChargerWorkbenchIcon,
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
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import {
  getEnvironments,
  runAirportEgse,
  runPortColdIroning,
  runRailRegenEss,
  type AirportEgseRequest,
  type AirportEgseResponse,
  type Environment,
  type PortColdIroningRequest,
  type PortColdIroningResponse,
  type RailRegenEssRequest,
  type RailRegenEssResponse,
  type TransportHubsHydratedEnvironment,
} from '@/lib/api'

type TabId = 'port' | 'airport' | 'rail'

const HOURS_24 = Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, '0')}:00`)

// Synthetic 24-hour EPEX-like day-ahead electricity price profile (EUR/kWh)
const SAMPLE_ELEC_PRICES_KWH: number[] = [
  0.055, 0.048, 0.042, 0.040, 0.046, 0.072,
  0.118, 0.165, 0.152, 0.105, 0.068, 0.045,
  0.032, 0.038, 0.058, 0.095, 0.158, 0.228,
  0.245, 0.205, 0.152, 0.112, 0.082, 0.062,
]

const SAMPLE_AMBIENT_TEMP_C: number[] = [
  12.0, 11.0, 11.0, 10.5, 11.0, 12.5,
  15.0, 18.0, 21.0, 23.5, 25.5, 27.0,
  28.0, 28.5, 27.5, 26.0, 24.0, 21.5,
  19.0, 17.0, 15.5, 14.5, 13.5, 12.5,
]

const SAMPLE_AIRPORT_BASE_KW: number[] = [
  220, 220, 220, 220, 220, 220,
  380, 380, 380, 380, 380, 380,
  380, 380, 380, 380, 380, 380,
  260, 260, 260, 260, 260, 260,
]

const SAMPLE_RAIL_TRACTION_KW: number[] = [
  420, 360, 320, 340, 520, 980,
  1650, 2250, 2150, 1580, 1320, 1280,
  1350, 1420, 1580, 1850, 2320, 2450,
  2050, 1480, 1120, 880, 680, 520,
]

const SAMPLE_RAIL_REGEN_KW: number[] = [
  140, 120, 105, 115, 190, 380,
  620, 840, 790, 580, 490, 470,
  500, 530, 600, 710, 880, 920,
  760, 540, 410, 310, 230, 175,
]

function parsePositiveNumber(raw: string, fallback: number, min = 0): number {
  const n = Number(raw)
  if (!Number.isFinite(n) || n < min) return fallback
  return n
}

function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtPct(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return `${fmtNum(value, digits)}%`
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === 'AbortError'
}

function ProvenanceBanner({
  hydrated,
  presetLabel,
}: {
  hydrated: TransportHubsHydratedEnvironment | null | undefined
  presetLabel: string
}) {
  const overrideEntries = hydrated ? Object.entries(hydrated.applied_overrides) : []
  return (
    <Card surface="subtle" rounded="xl">
      <CardContent className="flex flex-col gap-2 p-4">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant="warning" size="sm">
              Sample scenario (labelled)
            </Badge>
            {hydrated ? (
              <Badge variant="success" size="sm">
                Environment hydrated: {hydrated.environment_name} ({hydrated.country})
              </Badge>
            ) : (
              <Badge variant="neutral" size="sm">
                Standalone synthetic preset
              </Badge>
            )}
            <Text as="span" size="xs" tone="soft">
              {presetLabel}
            </Text>
          </div>

          {hydrated && overrideEntries.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5">
              {overrideEntries.map(([key, val]) => (
                <Badge key={key} variant="outline" size="xs">
                  {key}={typeof val === 'number' ? fmtNum(val, 2) : String(val)}
                </Badge>
              ))}
            </div>
          )}
        </div>

        {hydrated && hydrated.notes.length > 0 && (
          <div className="flex flex-col gap-0.5">
            {hydrated.notes.map((note) => (
              <Text key={note} as="p" size="xs" tone="muted">
                {note}
              </Text>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export function TransportHubsWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const theme = useChartTheme()

  const [activeTab, setActiveTab] = useState<TabId>('port')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const parsedEnvId = selectedEnvId === 'none' ? null : Number(selectedEnvId)

  // ── Tab 1: Port Cold-Ironing OPS state ────────────────────────────────────
  const [portSubstationKw, setPortSubstationKw] = useState<string>('4000')
  const [portBessKwh, setPortBessKwh] = useState<string>('2500')
  const [portPeakTargetKw, setPortPeakTargetKw] = useState<string>('2200')
  const [portDemandCharge, setPortDemandCharge] = useState<string>('12')
  const [portFuelEuPenalty, setPortFuelEuPenalty] = useState<string>('1.50')
  const [portDieselPrice, setPortDieselPrice] = useState<string>('0.95')
  const [portLoading, setPortLoading] = useState<boolean>(false)
  const [portError, setPortError] = useState<string | null>(null)
  const [portResult, setPortResult] = useState<PortColdIroningResponse | null>(null)

  // ── Tab 2: Airport eGSE Microgrid state ───────────────────────────────────
  const [airportBessKwh, setAirportBessKwh] = useState<string>('1200')
  const [airportBessKw, setAirportBessKw] = useState<string>('450')
  const [airportReservePct, setAirportReservePct] = useState<string>('20')
  const [airportPeakCharge, setAirportPeakCharge] = useState<string>('14')
  const [airportElectricAcKwh, setAirportElectricAcKwh] = useState<string>('260')
  const [airportV2gEnabled, setAirportV2gEnabled] = useState<boolean>(true)
  const [airportLoading, setAirportLoading] = useState<boolean>(false)
  const [airportError, setAirportError] = useState<string | null>(null)
  const [airportResult, setAirportResult] = useState<AirportEgseResponse | null>(null)

  // ── Tab 3: Rail Regenerative Wayside ESS state ────────────────────────────
  const [railEssKwh, setRailEssKwh] = useState<string>('1500')
  const [railEssKw, setRailEssKw] = useState<string>('1000')
  const [railReceptivity, setRailReceptivity] = useState<string>('0.35')
  const [railDemandCharge, setRailDemandCharge] = useState<string>('15')
  const [railVoltageV, setRailVoltageV] = useState<'750' | '1500' | '3000'>('1500')
  const [railReversible, setRailReversible] = useState<boolean>(false)
  const [railLoading, setRailLoading] = useState<boolean>(false)
  const [railError, setRailError] = useState<string | null>(null)
  const [railResult, setRailResult] = useState<RailRegenEssResponse | null>(null)

  // Track which tabs have auto-run for the active (token, env) pair
  const autoRanKeyRef = useRef<Record<TabId, string | null>>({
    port: null,
    airport: null,
    rail: null,
  })
  const manualControllerRef = useRef<AbortController | null>(null)

  // Load user's environments for optional DB hydration (StrictMode-safe)
  useEffect(() => {
    if (!token) return
    let cancelled = false
    getEnvironments(token)
      .then((envs) => {
        if (!cancelled) setEnvironments(envs)
      })
      .catch(() => {
        if (!cancelled) setEnvironments([])
      })
    return () => {
      cancelled = true
    }
  }, [token])

  // Clean up any in-flight manual submission on unmount
  useEffect(() => {
    return () => {
      manualControllerRef.current?.abort()
    }
  }, [])

  // ── Build request payloads ────────────────────────────────────────────────

  const buildPortPayload = useCallback((): PortColdIroningRequest => {
    const bessCap = parsePositiveNumber(portBessKwh, 2500, 0)
    return {
      environment_id: parsedEnvId,
      horizon_steps: 24,
      step_hours: 1.0,
      substation_limit_kw: parsePositiveNumber(portSubstationKw, 4000, 100),
      berths: [
        {
          berth_id: 'B1',
          ops_type: 'hvsc_6_6kv',
          max_power_kw: 3000.0,
          grid_frequency_hz: 50,
        },
        {
          berth_id: 'B2',
          ops_type: 'hvsc_11kv',
          max_power_kw: 2500.0,
          grid_frequency_hz: 50,
        },
        {
          berth_id: 'B3',
          ops_type: 'none',
          max_power_kw: 0.0,
          standby_loss_kw: 0.0,
        },
      ],
      vessel_calls: [
        {
          call_id: 'CONT-01',
          berth_id: 'B1',
          vessel_type: 'container',
          gross_tonnage: 65000.0,
          arrival_step: 2,
          departure_step: 16,
          berth_load_kw: 1800.0,
          vessel_frequency_hz: 60,
          ops_ready: true,
          connect_steps: 1,
          disconnect_steps: 1,
        },
        {
          call_id: 'FERRY-02',
          berth_id: 'B2',
          vessel_type: 'passenger',
          gross_tonnage: 42000.0,
          arrival_step: 6,
          departure_step: 21,
          berth_load_kw: 1400.0,
          vessel_frequency_hz: 50,
          ops_ready: true,
          connect_steps: 1,
          disconnect_steps: 1,
        },
        {
          call_id: 'BULK-03',
          berth_id: 'B3',
          vessel_type: 'bulk',
          gross_tonnage: 18000.0,
          arrival_step: 4,
          departure_step: 12,
          berth_load_kw: 450.0,
          vessel_frequency_hz: 60,
          ops_ready: false,
        },
      ],
      electricity_price_eur_per_kwh: SAMPLE_ELEC_PRICES_KWH,
      demand_charge_eur_per_kw: parsePositiveNumber(portDemandCharge, 12, 0),
      diesel_price_eur_per_l: parsePositiveNumber(portDieselPrice, 0.95, 0),
      carbon_price_eur_per_tonne: 85.0,
      fueleu_penalty_eur_per_kwh: parsePositiveNumber(portFuelEuPenalty, 1.5, 0),
      bess:
        bessCap > 0
          ? {
              capacity_kwh: bessCap,
              max_charge_kw: Math.max(250, Math.round(bessCap * 0.48)),
              max_discharge_kw: Math.max(250, Math.round(bessCap * 0.48)),
              soc_min: 0.1,
              soc_max: 0.9,
              soc_init: 0.5,
              peak_shave_target_kw: parsePositiveNumber(portPeakTargetKw, 2200, 0),
            }
          : null,
      include_timeseries: true,
    }
  }, [
    parsedEnvId,
    portBessKwh,
    portDemandCharge,
    portDieselPrice,
    portFuelEuPenalty,
    portPeakTargetKw,
    portSubstationKw,
  ])

  const buildAirportPayload = useCallback((): AirportEgseRequest => {
    const bessCap = parsePositiveNumber(airportBessKwh, 1200, 0)
    const bessPower = parsePositiveNumber(airportBessKw, 450, 0)
    const reserveSoc = Math.min(0.5, Math.max(0, parsePositiveNumber(airportReservePct, 20, 0) / 100))
    const acEnergy = Math.min(480, parsePositiveNumber(airportElectricAcKwh, 260, 0))
    return {
      environment_id: parsedEnvId,
      import_prices_eur_per_kwh: SAMPLE_ELEC_PRICES_KWH,
      export_price_ratio: 0.75,
      dt_hours: 1.0,
      ambient_temp_c: SAMPLE_AMBIENT_TEMP_C,
      terminal_base_load_kw: SAMPLE_AIRPORT_BASE_KW,
      turnarounds: [
        {
          flight_id: 'KL102',
          aircraft_class: 'narrow_body',
          t_arr: 6,
          t_dep: 9,
        },
        {
          flight_id: 'KL408',
          aircraft_class: 'wide_body',
          t_arr: 11,
          t_dep: 15,
        },
        {
          flight_id: 'EV09',
          aircraft_class: 'regional_electric',
          t_arr: 15,
          t_dep: 18,
          energy_kwh: acEnergy,
          p_max_kw: 180.0,
        },
      ],
      egse_sessions: [
        {
          session_id: 'TUG-01',
          equipment_type: 'pushback_tug',
          t_arr: 5,
          t_dep: 16,
          battery_capacity_kwh: 180.0,
          soc_init: 0.25,
          soc_target: 0.9,
          p_charge_max_kw: 60.0,
          v2g_enabled: airportV2gEnabled,
          p_discharge_max_kw: airportV2gEnabled ? 50.0 : null,
        },
        {
          session_id: 'BAG-02',
          equipment_type: 'baggage_tractor',
          t_arr: 14,
          t_dep: 23,
          battery_capacity_kwh: 120.0,
          soc_init: 0.2,
          soc_target: 0.88,
          p_charge_max_kw: 44.0,
          v2g_enabled: false,
        },
      ],
      bess:
        bessCap > 0
          ? {
              capacity_kwh: bessCap,
              p_charge_max_kw: bessPower,
              p_discharge_max_kw: bessPower,
              soc_min: 0.1,
              soc_max: 0.95,
              emergency_reserve_soc: reserveSoc,
              soc_init: Math.max(0.55, reserveSoc),
              soc_terminal_min: Math.max(0.4, reserveSoc),
              soc_terminal_max: 0.9,
              degradation_eur_per_kwh: 0.015,
            }
          : null,
      peak_demand_charge_eur_per_kw: parsePositiveNumber(airportPeakCharge, 14, 0),
    }
  }, [
    airportBessKw,
    airportBessKwh,
    airportElectricAcKwh,
    airportPeakCharge,
    airportReservePct,
    airportV2gEnabled,
    parsedEnvId,
  ])

  const buildRailPayload = useCallback((): RailRegenEssRequest => {
    const essCap = parsePositiveNumber(railEssKwh, 1500, 0)
    const essPower = parsePositiveNumber(railEssKw, 1000, 0)
    const receptivity = Math.min(1.0, Math.max(0.0, parsePositiveNumber(railReceptivity, 0.35, 0)))
    return {
      environment_id: parsedEnvId,
      traction_demand_kw: SAMPLE_RAIL_TRACTION_KW,
      regen_braking_kw: SAMPLE_RAIL_REGEN_KW,
      import_price_eur_per_kwh: SAMPLE_ELEC_PRICES_KWH,
      export_price_eur_per_kwh: 0.03,
      receptivity_fraction: receptivity,
      step_hours: 1.0,
      nominal_voltage_v: Number(railVoltageV),
      reversible_substation: railReversible,
      capacity_kwh: essCap,
      p_charge_max_kw: essPower,
      p_discharge_max_kw: essPower,
      soc_min: 0.1,
      soc_max: 0.9,
      soc_init: 0.5,
      enforce_terminal_soc: true,
      demand_charge_eur_per_kw: parsePositiveNumber(railDemandCharge, 15, 0),
    }
  }, [
    parsedEnvId,
    railDemandCharge,
    railEssKw,
    railEssKwh,
    railReceptivity,
    railReversible,
    railVoltageV,
  ])

  // ── Runners with AbortController support ──────────────────────────────────

  const executePort = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setPortLoading(true)
      setPortError(null)
      try {
        const res = await runPortColdIroning(token, buildPortPayload(), signal)
        if (!signal?.aborted) setPortResult(res)
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setPortError(err instanceof Error ? err.message : 'Port cold-ironing simulation failed')
        }
      } finally {
        if (!signal?.aborted) setPortLoading(false)
      }
    },
    [buildPortPayload, token],
  )

  const executeAirport = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setAirportLoading(true)
      setAirportError(null)
      try {
        const res = await runAirportEgse(token, buildAirportPayload(), signal)
        if (!signal?.aborted) setAirportResult(res)
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setAirportError(err instanceof Error ? err.message : 'Airport eGSE simulation failed')
        }
      } finally {
        if (!signal?.aborted) setAirportLoading(false)
      }
    },
    [buildAirportPayload, token],
  )

  const executeRail = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setRailLoading(true)
      setRailError(null)
      try {
        const res = await runRailRegenEss(token, buildRailPayload(), signal)
        if (!signal?.aborted) setRailResult(res)
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setRailError(err instanceof Error ? err.message : 'Rail regenerative ESS simulation failed')
        }
      } finally {
        if (!signal?.aborted) setRailLoading(false)
      }
    },
    [buildRailPayload, token],
  )

  const runManual = useCallback(
    (tab: TabId) => {
      manualControllerRef.current?.abort()
      const controller = new AbortController()
      manualControllerRef.current = controller
      if (tab === 'port') void executePort(controller.signal)
      else if (tab === 'airport') void executeAirport(controller.signal)
      else void executeRail(controller.signal)
    },
    [executeAirport, executePort, executeRail],
  )

  // StrictMode-safe auto-run with AbortController cleanup when tab/env/token changes
  useEffect(() => {
    if (!token) return
    const runKey = `${token.slice(0, 8)}:${selectedEnvId}`
    if (autoRanKeyRef.current[activeTab] === runKey) return

    const controller = new AbortController()
    const run = async () => {
      if (activeTab === 'port') await executePort(controller.signal)
      else if (activeTab === 'airport') await executeAirport(controller.signal)
      else await executeRail(controller.signal)
      if (!controller.signal.aborted) {
        autoRanKeyRef.current[activeTab] = runKey
      }
    }
    void run()

    return () => {
      controller.abort()
    }
  }, [activeTab, executeAirport, executePort, executeRail, selectedEnvId, token])

  // ── ECharts Options ───────────────────────────────────────────────────────

  const portChartOption = useMemo<EChartsOption>(() => {
    const ts = portResult?.timeseries
    if (!ts) return {}
    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: theme.tooltipBg,
        borderColor: theme.tooltipBorder,
        textStyle: { color: theme.tooltipText, fontFamily: theme.monoFont },
      },
      legend: {
        top: 0,
        textStyle: { color: theme.softColor },
      },
      grid: { left: 56, right: 56, top: 40, bottom: 32 },
      xAxis: {
        type: 'category',
        data: HOURS_24.slice(0, ts.ops_delivered_kw.length),
        axisLabel: { color: theme.axisColor },
        axisLine: { lineStyle: { color: theme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (kW)',
          nameTextStyle: { color: theme.axisColor },
          axisLabel: { color: theme.axisColor },
          splitLine: { lineStyle: { color: theme.gridColor } },
        },
        {
          type: 'value',
          name: 'SoC (%)',
          min: 0,
          max: 100,
          nameTextStyle: { color: theme.axisColor },
          axisLabel: { color: theme.axisColor, formatter: '{value}%' },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'OPS Delivered (kW)',
          type: 'bar',
          stack: 'vessel',
          data: ts.ops_delivered_kw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: withAlpha(theme.status.emerald, 0.78) },
        },
        {
          name: 'Aux Diesel (kW)',
          type: 'bar',
          stack: 'vessel',
          data: ts.aux_diesel_kw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: withAlpha(theme.status.orange, 0.8) },
        },
        {
          name: 'Grid Import (kW)',
          type: 'line',
          smooth: true,
          data: ts.grid_import_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2.5, color: theme.status.blue },
          itemStyle: { color: theme.status.blue },
        },
        {
          name: 'BESS Discharge (kW)',
          type: 'line',
          smooth: true,
          data: ts.bess_discharge_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2, type: 'dashed', color: theme.status.violet },
          itemStyle: { color: theme.status.violet },
        },
        {
          name: 'BESS SoC (%)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: ts.bess_soc.map((v) => Number((v * 100).toFixed(1))),
          lineStyle: { width: 2, color: theme.status.cyan },
          itemStyle: { color: theme.status.cyan },
        },
      ],
    }
  }, [portResult, theme])

  const airportChartOption = useMemo<EChartsOption>(() => {
    if (!airportResult) return {}
    const { profiles, apron_loads, flexible } = airportResult
    const soc = flexible.bess_dispatch.soc_trajectory.slice(0, profiles.flexible_grid_import_kw.length)
    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: theme.tooltipBg,
        borderColor: theme.tooltipBorder,
        textStyle: { color: theme.tooltipText, fontFamily: theme.monoFont },
      },
      legend: {
        top: 0,
        textStyle: { color: theme.softColor },
      },
      grid: { left: 56, right: 56, top: 40, bottom: 32 },
      xAxis: {
        type: 'category',
        data: HOURS_24.slice(0, profiles.flexible_grid_import_kw.length),
        axisLabel: { color: theme.axisColor },
        axisLine: { lineStyle: { color: theme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (kW)',
          nameTextStyle: { color: theme.axisColor },
          axisLabel: { color: theme.axisColor },
          splitLine: { lineStyle: { color: theme.gridColor } },
        },
        {
          type: 'value',
          name: 'SoC (%)',
          min: 0,
          max: 100,
          nameTextStyle: { color: theme.axisColor },
          axisLabel: { color: theme.axisColor, formatter: '{value}%' },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Apron GPU + PCA (kW)',
          type: 'bar',
          data: apron_loads.apron_fixed_kw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: withAlpha(theme.status.indigo, 0.55) },
        },
        {
          name: 'Baseline Grid Import (kW)',
          type: 'line',
          smooth: true,
          data: profiles.baseline_grid_import_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2, type: 'dashed', color: theme.status.orange },
          itemStyle: { color: theme.status.orange },
        },
        {
          name: 'Coordinated Grid Import (kW)',
          type: 'line',
          smooth: true,
          data: profiles.flexible_grid_import_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2.5, color: theme.status.emerald },
          itemStyle: { color: theme.status.emerald },
        },
        {
          name: 'Coordinated eGSE Net (kW)',
          type: 'line',
          smooth: true,
          data: profiles.flexible_egse_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 1.8, color: theme.status.blue },
          itemStyle: { color: theme.status.blue },
        },
        {
          name: 'BESS SoC (%)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: soc.map((v) => Number((v * 100).toFixed(1))),
          lineStyle: { width: 2, color: theme.status.violet },
          itemStyle: { color: theme.status.violet },
        },
      ],
    }
  }, [airportResult, theme])

  const railChartOption = useMemo<EChartsOption>(() => {
    const ts = railResult?.timeseries
    if (!ts) return {}
    return {
      tooltip: {
        trigger: 'axis',
        backgroundColor: theme.tooltipBg,
        borderColor: theme.tooltipBorder,
        textStyle: { color: theme.tooltipText, fontFamily: theme.monoFont },
      },
      legend: {
        top: 0,
        textStyle: { color: theme.softColor },
      },
      grid: { left: 56, right: 56, top: 40, bottom: 32 },
      xAxis: {
        type: 'category',
        data: HOURS_24.slice(0, ts.traction_demand_kw.length),
        axisLabel: { color: theme.axisColor },
        axisLine: { lineStyle: { color: theme.borderColor } },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Power (kW)',
          nameTextStyle: { color: theme.axisColor },
          axisLabel: { color: theme.axisColor },
          splitLine: { lineStyle: { color: theme.gridColor } },
        },
        {
          type: 'value',
          name: 'SoC (%)',
          min: 0,
          max: 100,
          nameTextStyle: { color: theme.axisColor },
          axisLabel: { color: theme.axisColor, formatter: '{value}%' },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: 'Regen Captured by ESS (kW)',
          type: 'bar',
          stack: 'regen',
          data: ts.regen_to_ess_kw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: withAlpha(theme.status.emerald, 0.78) },
        },
        {
          name: 'Rheostatic Waste (kW)',
          type: 'bar',
          stack: 'regen',
          data: ts.regen_rheostatic_waste_kw.map((v) => Number(v.toFixed(1))),
          itemStyle: { color: withAlpha(theme.status.red, 0.75) },
        },
        {
          name: 'Traction Demand (kW)',
          type: 'line',
          smooth: true,
          data: ts.traction_demand_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2, type: 'dashed', color: theme.status.orange },
          itemStyle: { color: theme.status.orange },
        },
        {
          name: 'Grid Import (kW)',
          type: 'line',
          smooth: true,
          data: ts.grid_import_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2.5, color: theme.status.blue },
          itemStyle: { color: theme.status.blue },
        },
        {
          name: 'ESS Discharge (kW)',
          type: 'line',
          smooth: true,
          data: ts.ess_discharge_kw.map((v) => Number(v.toFixed(1))),
          lineStyle: { width: 2, color: theme.status.cyan },
          itemStyle: { color: theme.status.cyan },
        },
        {
          name: 'ESS SoC (%)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          data: ts.ess_soc.map((v) => Number((v * 100).toFixed(1))),
          lineStyle: { width: 2, color: theme.status.violet },
          itemStyle: { color: theme.status.violet },
        },
      ],
    }
  }, [railResult, theme])

  const maxRailConservationErr = useMemo(() => {
    if (!railResult) return null
    return Math.max(...Object.values(railResult.conservation).map((v) => Math.abs(v)))
  }, [railResult])

  return (
    <DashboardPageShell maxWidth="4xl">
      <PageHeader
        title="Electrified Transport Hubs Studio"
        description="Simulate multi-berth ISO/IEC/IEEE 80005 port cold-ironing OPS and FuelEU Maritime compliance, airport eGSE & regional electric aircraft microgrids, and EN 50163 rail regenerative braking wayside ESS."
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Field className="min-w-56">
              <FieldLabel htmlFor="transport-env-select">Hydrate from DB environment</FieldLabel>
              <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                <SelectTrigger id="transport-env-select" aria-label="Hydrate from DB environment">
                  <SelectValue placeholder="Standalone preset" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Standalone synthetic preset</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
          </div>
        }
      />

      <Tabs
        value={activeTab}
        onValueChange={(v) => setActiveTab(v as TabId)}
        className="flex flex-col gap-5"
      >
        <TabsList>
          <TabsTrigger value="port">Port Cold-Ironing OPS</TabsTrigger>
          <TabsTrigger value="airport">Airport eGSE Microgrid</TabsTrigger>
          <TabsTrigger value="rail">Rail Regenerative Wayside ESS</TabsTrigger>
        </TabsList>

        {/* ── TAB 1: PORT COLD-IRONING OPS ───────────────────────────────── */}
        <TabsContent value="port" className="flex flex-col gap-5">
          <ProvenanceBanner
            hydrated={portResult?.hydrated_from_environment}
            presetLabel="3-berth North Sea terminal (6.6 kV & 11 kV HVSC + non-OPS berth), 24h vessel schedule"
          />

          <Card rounded="xl">
            <CardHeader>
              <CardTitle>Shore-Power Terminal & FuelEU Maritime Parameters</CardTitle>
              <CardDescription>
                Configure feeder capacity, shore-side peak-shaving BESS, demand tariffs, and FuelEU Article 23 penalty rates.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <Field>
                <FieldLabel htmlFor="port-substation">Substation Limit (kW)</FieldLabel>
                <Input
                  id="port-substation"
                  type="number"
                  min={100}
                  step={100}
                  value={portSubstationKw}
                  onChange={(e) => setPortSubstationKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="port-bess">Shore BESS Capacity (kWh)</FieldLabel>
                <Input
                  id="port-bess"
                  type="number"
                  min={0}
                  step={250}
                  value={portBessKwh}
                  onChange={(e) => setPortBessKwh(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="port-peak-target">Peak-Shave Target (kW)</FieldLabel>
                <Input
                  id="port-peak-target"
                  type="number"
                  min={0}
                  step={100}
                  value={portPeakTargetKw}
                  onChange={(e) => setPortPeakTargetKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="port-demand-charge">Demand Charge (EUR/kW)</FieldLabel>
                <Input
                  id="port-demand-charge"
                  type="number"
                  min={0}
                  step={1}
                  value={portDemandCharge}
                  onChange={(e) => setPortDemandCharge(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="port-fueleu">FuelEU Penalty (EUR/kWh)</FieldLabel>
                <Input
                  id="port-fueleu"
                  type="number"
                  min={0}
                  step={0.1}
                  value={portFuelEuPenalty}
                  onChange={(e) => setPortFuelEuPenalty(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="port-diesel">Marine Diesel Price (EUR/L)</FieldLabel>
                <Input
                  id="port-diesel"
                  type="number"
                  min={0}
                  step={0.05}
                  value={portDieselPrice}
                  onChange={(e) => setPortDieselPrice(e.target.value)}
                />
              </Field>
              <div className="flex items-end sm:col-span-2 lg:col-span-3">
                <Button onClick={() => runManual('port')} disabled={portLoading || !token}>
                  <EvChargerWorkbenchIcon className="mr-1.5 size-4" aria-hidden="true" />
                  {portLoading ? 'Running Port OPS Simulation…' : 'Run Port Cold-Ironing Dispatch'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {portError && (
            <Alert variant="danger" title="Port simulation error">
              {portError}
            </Alert>
          )}

          {portResult && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl">
                  <CardStat
                    label="Total Cost Savings"
                    value={`€${fmtNum(portResult.financials.total_cost_savings_eur, 0)}`}
                    sublabel={`Annualized €${fmtNum(portResult.financials.annualized_savings_eur, 0)}/yr`}
                    tone="success"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="FuelEU Penalty Avoided"
                    value={`€${fmtNum(portResult.fueleu_maritime.avoided_penalty_eur, 0)}`}
                    sublabel={`${fmtNum(portResult.fueleu_maritime.in_scope_compliant_hours, 1)}h compliant`}
                    tone="brand"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="OPS Coverage Ratio"
                    value={fmtPct(portResult.energy_summary.ops_coverage_ratio * 100, 1)}
                    sublabel={`Peak shaved ${fmtNum(portResult.energy_summary.peak_demand_reduction_kw, 0)} kW`}
                    tone="blue"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="Net CO₂ Avoided"
                    value={`${fmtNum(portResult.emissions.net_co2_avoided_kg, 0)}`}
                    unit="kg"
                    sublabel={`NOx -${fmtNum(portResult.emissions.avoided_nox_kg, 1)} kg · PM2.5 -${fmtNum(portResult.emissions.avoided_pm25_kg, 1)} kg`}
                    tone="violet"
                  />
                </Card>
              </div>

              <ChartCard
                title="24-Hour Berth Cold-Ironing & Shore BESS Dispatch"
                description={`Power balance residual ${portResult.energy_summary.max_power_balance_residual_kw.toExponential(1)} kW · BESS conservation ${portResult.energy_summary.bess_energy_conservation_residual_kwh.toExponential(1)} kWh`}
                loading={portLoading}
                height={360}
              >
                <EChartsBase option={portChartOption} height={340} />
              </ChartCard>

              <Card rounded="xl">
                <CardHeader>
                  <CardTitle>Vessel Call OPS & FuelEU Maritime Accounting</CardTitle>
                  <CardDescription>
                    Per-call shore power delivery, static frequency converter engagement, and FuelEU Article 23 compliance.
                  </CardDescription>
                </CardHeader>
                <CardContent className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Call</TableHead>
                        <TableHead>Berth / OPS</TableHead>
                        <TableHead>Vessel</TableHead>
                        <TableHead>SFC</TableHead>
                        <TableHead>OPS Delivered</TableHead>
                        <TableHead>Aux Diesel</TableHead>
                        <TableHead>FuelEU Scope</TableHead>
                        <TableHead>Avoided Penalty</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {portResult.call_results.map((call) => (
                        <TableRow key={call.call_id}>
                          <TableCell className="font-medium">{call.call_id}</TableCell>
                          <TableCell>
                            {call.berth_id} ({call.ops_type})
                          </TableCell>
                          <TableCell>
                            {call.vessel_type} · {fmtNum(call.gross_tonnage, 0)} GT
                          </TableCell>
                          <TableCell>
                            <Badge variant={call.sfc_engaged ? 'info' : 'neutral'} size="xs">
                              {call.sfc_engaged ? '60/50 Hz SFC' : 'Direct'}
                            </Badge>
                          </TableCell>
                          <TableCell>{fmtNum(call.ops_delivered_kwh, 0)} kWh</TableCell>
                          <TableCell>{fmtNum(call.aux_diesel_kwh, 0)} kWh</TableCell>
                          <TableCell>
                            <Badge variant={call.fueleu_in_scope ? 'success' : 'neutral'} size="xs">
                              {call.fueleu_in_scope ? 'In-Scope' : 'Exempt'}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            €{fmtNum(call.baseline_fueleu_penalty_eur - call.fueleu_penalty_eur, 0)}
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

        {/* ── TAB 2: AIRPORT eGSE MICROGRID ──────────────────────────────── */}
        <TabsContent value="airport" className="flex flex-col gap-5">
          <ProvenanceBanner
            hydrated={airportResult?.hydrated_from_environment}
            presetLabel="3 flight turnarounds (narrow-body, wide-body, regional electric) + 2 eGSE fleets with BESS peak shaving"
          />

          <Card rounded="xl">
            <CardHeader>
              <CardTitle>Airport Apron, eGSE Fleet & BESS Reserve Controls</CardTitle>
              <CardDescription>
                Co-optimize uncoordinated plug-and-charge baseline vs smart eGSE/V2G scheduling and exact Bellman BESS peak shaving.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <Field>
                <FieldLabel htmlFor="airport-bess-kwh">Microgrid BESS Capacity (kWh)</FieldLabel>
                <Input
                  id="airport-bess-kwh"
                  type="number"
                  min={0}
                  step={100}
                  value={airportBessKwh}
                  onChange={(e) => setAirportBessKwh(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="airport-bess-kw">BESS Inverter Power (kW)</FieldLabel>
                <Input
                  id="airport-bess-kw"
                  type="number"
                  min={0}
                  step={50}
                  value={airportBessKw}
                  onChange={(e) => setAirportBessKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="airport-reserve">Emergency Reserve SoC (%)</FieldLabel>
                <Input
                  id="airport-reserve"
                  type="number"
                  min={0}
                  max={50}
                  step={5}
                  value={airportReservePct}
                  onChange={(e) => setAirportReservePct(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="airport-peak-charge">Peak Demand Charge (EUR/kW)</FieldLabel>
                <Input
                  id="airport-peak-charge"
                  type="number"
                  min={0}
                  step={1}
                  value={airportPeakCharge}
                  onChange={(e) => setAirportPeakCharge(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="airport-ac-energy">e-Aircraft Turnaround Charge (kWh)</FieldLabel>
                <Input
                  id="airport-ac-energy"
                  type="number"
                  min={0}
                  max={480}
                  step={20}
                  value={airportElectricAcKwh}
                  onChange={(e) => setAirportElectricAcKwh(e.target.value)}
                />
              </Field>
              <Field className="flex flex-col justify-end">
                <Card surface="subtle">
                  <CardContent className="flex items-center justify-between px-3 py-2">
                    <FieldLabel htmlFor="airport-v2g-switch" className="mb-0">
                      Pushback Tug V2G
                    </FieldLabel>
                    <Switch
                      id="airport-v2g-switch"
                      checked={airportV2gEnabled}
                      onCheckedChange={setAirportV2gEnabled}
                    />
                  </CardContent>
                </Card>
              </Field>
              <div className="flex items-end sm:col-span-2 lg:col-span-3">
                <Button onClick={() => runManual('airport')} disabled={airportLoading || !token}>
                  <EvChargerWorkbenchIcon className="mr-1.5 size-4" aria-hidden="true" />
                  {airportLoading ? 'Optimizing Airport Microgrid…' : 'Run Airport eGSE Co-Optimization'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {airportError && (
            <Alert variant="danger" title="Airport simulation error">
              {airportError}
            </Alert>
          )}

          {airportResult && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl">
                  <CardStat
                    label="Total OPEX Savings"
                    value={`€${fmtNum(airportResult.kpis.total_opex_savings_eur, 1)}`}
                    sublabel={`${fmtPct(airportResult.kpis.total_opex_savings_pct, 1)} vs ASAP baseline`}
                    tone="success"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="Peak Feeder Reduction"
                    value={`${fmtNum(airportResult.kpis.peak_feeder_reduction_kw, 0)}`}
                    unit="kW"
                    sublabel={`${fmtPct(airportResult.kpis.peak_feeder_reduction_pct, 1)} peak shaved`}
                    tone="blue"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="Avoided APU + Diesel CO₂"
                    value={`${fmtNum(airportResult.kpis.avoided_fossil_co2_kg, 0)}`}
                    unit="kg"
                    sublabel={`APU ${fmtNum(airportResult.kpis.avoided_apu_co2_kg, 0)} kg · eGSE ${fmtNum(airportResult.kpis.avoided_diesel_gse_co2_kg, 0)} kg`}
                    tone="brand"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="Emergency Reserve"
                    value={`${fmtNum(airportResult.kpis.emergency_reserve_kwh, 0)}`}
                    unit="kWh"
                    sublabel={`Unserved ${fmtNum(airportResult.kpis.unserved_turnaround_energy_kwh, 2)} kWh`}
                    tone="violet"
                  />
                </Card>
              </div>

              <ChartCard
                title="Baseline vs Coordinated Airport Feeder & BESS Dispatch"
                description={`Baseline peak ${fmtNum(airportResult.baseline.peak_import_kw, 0)} kW → Coordinated peak ${fmtNum(airportResult.flexible.peak_import_kw, 0)} kW`}
                loading={airportLoading}
                height={360}
              >
                <EChartsBase option={airportChartOption} height={340} />
              </ChartCard>

              <Card rounded="xl">
                <CardHeader>
                  <CardTitle>Baseline vs Coordinated Microgrid Economics</CardTitle>
                  <CardDescription>
                    Comparison of uncoordinated plug-and-charge baseline against coordinated eGSE, electric aircraft, and BESS dispatch.
                  </CardDescription>
                </CardHeader>
                <CardContent className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Metric</TableHead>
                        <TableHead>Uncoordinated Baseline</TableHead>
                        <TableHead>Coordinated Microgrid</TableHead>
                        <TableHead>Delta</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      <TableRow>
                        <TableCell className="font-medium">Total Cost (EUR)</TableCell>
                        <TableCell>€{fmtNum(airportResult.baseline.total_cost_eur, 2)}</TableCell>
                        <TableCell>€{fmtNum(airportResult.flexible.total_cost_eur, 2)}</TableCell>
                        <TableCell>-€{fmtNum(airportResult.kpis.total_opex_savings_eur, 2)}</TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Energy Cost (EUR)</TableCell>
                        <TableCell>€{fmtNum(airportResult.baseline.energy_cost_eur, 2)}</TableCell>
                        <TableCell>€{fmtNum(airportResult.flexible.energy_cost_eur, 2)}</TableCell>
                        <TableCell>
                          €{fmtNum(airportResult.flexible.energy_cost_eur - airportResult.baseline.energy_cost_eur, 2)}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Peak Demand Cost (EUR)</TableCell>
                        <TableCell>€{fmtNum(airportResult.baseline.peak_demand_cost_eur, 2)}</TableCell>
                        <TableCell>€{fmtNum(airportResult.flexible.peak_demand_cost_eur, 2)}</TableCell>
                        <TableCell>
                          €{fmtNum(airportResult.flexible.peak_demand_cost_eur - airportResult.baseline.peak_demand_cost_eur, 2)}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Peak Feeder Import (kW)</TableCell>
                        <TableCell>{fmtNum(airportResult.baseline.peak_import_kw, 1)} kW</TableCell>
                        <TableCell>{fmtNum(airportResult.flexible.peak_import_kw, 1)} kW</TableCell>
                        <TableCell>-{fmtNum(airportResult.kpis.peak_feeder_reduction_kw, 1)} kW</TableCell>
                      </TableRow>
                    </TableBody>
                  </Table>
                </CardContent>
              </Card>
            </>
          )}
        </TabsContent>

        {/* ── TAB 3: RAIL REGENERATIVE WAYSIDE ESS ───────────────────────── */}
        <TabsContent value="rail" className="flex flex-col gap-5">
          <ProvenanceBanner
            hydrated={railResult?.hydrated_from_environment}
            presetLabel="EN 50163 DC traction substation with 24h commuter peaks, regenerative braking & wayside ESS"
          />

          <Card rounded="xl">
            <CardHeader>
              <CardTitle>EN 50163 Traction Substation & Wayside ESS Sizing</CardTitle>
              <CardDescription>
                Evaluate regenerative braking capture vs rheostatic resistor losses, wayside ESS arbitrage, and substation peak shaving.
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <Field>
                <FieldLabel htmlFor="rail-ess-kwh">Wayside ESS Capacity (kWh)</FieldLabel>
                <Input
                  id="rail-ess-kwh"
                  type="number"
                  min={0}
                  step={100}
                  value={railEssKwh}
                  onChange={(e) => setRailEssKwh(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="rail-ess-kw">ESS Power Rating (kW)</FieldLabel>
                <Input
                  id="rail-ess-kw"
                  type="number"
                  min={0}
                  step={100}
                  value={railEssKw}
                  onChange={(e) => setRailEssKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="rail-receptivity">Train-to-Train Receptivity (0–1)</FieldLabel>
                <Input
                  id="rail-receptivity"
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={railReceptivity}
                  onChange={(e) => setRailReceptivity(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="rail-demand-charge">Demand Charge (EUR/kW)</FieldLabel>
                <Input
                  id="rail-demand-charge"
                  type="number"
                  min={0}
                  step={1}
                  value={railDemandCharge}
                  onChange={(e) => setRailDemandCharge(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="rail-voltage">Nominal Catenary Voltage</FieldLabel>
                <Select
                  value={railVoltageV}
                  onValueChange={(v) => setRailVoltageV(v as '750' | '1500' | '3000')}
                >
                  <SelectTrigger id="rail-voltage" aria-label="Nominal Catenary Voltage">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="750">750 V DC (Metro / Light Rail)</SelectItem>
                    <SelectItem value="1500">1,500 V DC (Suburban / Mainline)</SelectItem>
                    <SelectItem value="3000">3,000 V DC (Heavy Mainline)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field className="flex flex-col justify-end">
                <Card surface="subtle">
                  <CardContent className="flex items-center justify-between px-3 py-2">
                    <FieldLabel htmlFor="rail-rev-switch" className="mb-0">
                      Reversible Substation
                    </FieldLabel>
                    <Switch
                      id="rail-rev-switch"
                      checked={railReversible}
                      onCheckedChange={setRailReversible}
                    />
                  </CardContent>
                </Card>
              </Field>
              <div className="flex items-end sm:col-span-2 lg:col-span-3">
                <Button onClick={() => runManual('rail')} disabled={railLoading || !token}>
                  <EvChargerWorkbenchIcon className="mr-1.5 size-4" aria-hidden="true" />
                  {railLoading ? 'Optimizing Rail Wayside ESS…' : 'Run Rail Regenerative ESS Dispatch'}
                </Button>
              </div>
            </CardContent>
          </Card>

          {railError && (
            <Alert variant="danger" title="Rail simulation error">
              {railError}
            </Alert>
          )}

          {railResult && (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl">
                  <CardStat
                    label="Total Cost Savings"
                    value={`€${fmtNum(railResult.kpis.total_cost_savings_eur, 0)}`}
                    sublabel={`Energy €${fmtNum(railResult.kpis.energy_cost_savings_eur, 0)} + Demand €${fmtNum(railResult.kpis.demand_charge_savings_eur, 0)}`}
                    tone="success"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="Braking Recovery Ratio"
                    value={fmtPct(railResult.kpis.braking_recovery_ratio_pct, 1)}
                    sublabel={`Up from ${fmtPct(railResult.kpis.baseline_braking_recovery_ratio_pct, 1)} baseline`}
                    tone="brand"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="Rheostatic Waste Avoided"
                    value={`${fmtNum(railResult.kpis.rheostatic_waste_avoided_kwh, 0)}`}
                    unit="kWh"
                    sublabel={`ESS regen capture ${fmtNum(railResult.kpis.regen_to_ess_kwh, 0)} kWh`}
                    tone="blue"
                  />
                </Card>
                <Card rounded="xl">
                  <CardStat
                    label="Substation Peak Shaved"
                    value={`${fmtNum(railResult.kpis.substation_peak_shaved_kw, 0)}`}
                    unit="kW"
                    sublabel={`CO₂ avoided ${fmtNum(railResult.kpis.co2_avoided_kg, 0)} kg`}
                    tone="violet"
                  />
                </Card>
              </div>

              <ChartCard
                title="24-Hour Rail Traction, Regenerative Capture & Wayside ESS Dispatch"
                description={`EN 50163 ${fmtNum(railResult.nominal_voltage_v, 0)} V DC · Max conservation residual ${maxRailConservationErr !== null ? maxRailConservationErr.toExponential(1) : '0.0e+0'} kW`}
                loading={railLoading}
                height={360}
              >
                <EChartsBase option={railChartOption} height={340} />
              </ChartCard>

              <Card rounded="xl">
                <CardHeader>
                  <CardTitle>No-ESS Baseline vs Wayside ESS Performance</CardTitle>
                  <CardDescription>
                    Full energy, peak demand, rheostatic loss, and physics conservation audit across the 24-hour commuter horizon.
                  </CardDescription>
                </CardHeader>
                <CardContent className="overflow-x-auto">
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Metric</TableHead>
                        <TableHead>Baseline (No ESS)</TableHead>
                        <TableHead>With Wayside ESS</TableHead>
                        <TableHead>Improvement</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      <TableRow>
                        <TableCell className="font-medium">Total Cost (EUR)</TableCell>
                        <TableCell>€{fmtNum(railResult.baseline_no_ess.total_cost_eur, 2)}</TableCell>
                        <TableCell>€{fmtNum(railResult.kpis.total_cost_eur, 2)}</TableCell>
                        <TableCell>-€{fmtNum(railResult.kpis.total_cost_savings_eur, 2)}</TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Peak Substation Import (kW)</TableCell>
                        <TableCell>{fmtNum(railResult.baseline_no_ess.peak_grid_import_kw, 1)} kW</TableCell>
                        <TableCell>{fmtNum(railResult.kpis.peak_grid_import_kw, 1)} kW</TableCell>
                        <TableCell>-{fmtNum(railResult.kpis.substation_peak_shaved_kw, 1)} kW</TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Rheostatic Braking Waste (kWh)</TableCell>
                        <TableCell>{fmtNum(railResult.baseline_no_ess.regen_rheostatic_waste_kwh, 0)} kWh</TableCell>
                        <TableCell>{fmtNum(railResult.kpis.regen_rheostatic_waste_kwh, 0)} kWh</TableCell>
                        <TableCell>-{fmtNum(railResult.kpis.rheostatic_waste_avoided_kwh, 0)} kWh</TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Grid CO₂ Emissions (kg)</TableCell>
                        <TableCell>{fmtNum(railResult.baseline_no_ess.co2_emissions_kg, 0)} kg</TableCell>
                        <TableCell>{fmtNum(railResult.kpis.co2_emissions_kg, 0)} kg</TableCell>
                        <TableCell>-{fmtNum(railResult.kpis.co2_avoided_kg, 0)} kg</TableCell>
                      </TableRow>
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
