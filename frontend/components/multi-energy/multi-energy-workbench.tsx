'use client'

import dynamic from 'next/dynamic'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { DashboardPageShell } from '@/components/layout'
import {
  MULTI_ENERGY_DESCRIPTION,
  MultiEnergyLoading,
} from '@/components/multi-energy/multi-energy-loading'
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
  HeatPumpWorkbenchIcon,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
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
  toast,
} from '@/components/ui'
import { showEnvironmentsFailed } from '@/components/layout/environments-failed'
import {
  DHN_SAMPLE_PRESETS,
  SECTOR_SAMPLE_PRESETS,
  THERMAL_SAMPLE_PRESETS,
  evaluateDistrictHeating,
  evaluateSectorCoupling,
  evaluateThermalFlex,
  getBuildings,
  getEnvironments,
  type Building,
  type ComfortCategory,
  type ConstructionClass,
  type DataSourceKind,
  type DistrictHeatingRequest,
  type DistrictHeatingResponse,
  type Environment,
  type PipeConfiguration,
  type SectorCouplingRequest,
  type SectorCouplingResponse,
  type ThermalFlexRequest,
  type ThermalFlexResponse,
} from '@/lib/api'

const EChartsBase = dynamic(
  () => import('@/components/charts/echarts-base').then((m) => ({ default: m.EChartsBase })),
  {
    ssr: false,
    loading: () => <Skeleton className="h-full w-full rounded-md" aria-label="Loading chart" />,
  },
)

type WorkbenchTab = 'thermal' | 'sector' | 'dhn'

function fmtNum(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function fmtSigned(value: number | null | undefined, digits = 1, unit = ''): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  const suffix = unit ? ` ${unit}` : ''
  return `${sign}${fmtNum(value, digits)}${suffix}`
}

function parseFinite(raw: string, fallback: number): number {
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : fallback
}

function DataSourceBadge({
  dataSource,
  isSample,
  environmentName,
}: {
  dataSource?: DataSourceKind
  isSample?: boolean
  environmentName?: string | null
}) {
  if (dataSource === 'environment_db') {
    return (
      <Badge variant="success" size="sm" dot>
        {environmentName ? `DB Environment: ${environmentName}` : 'DB Environment'}
      </Badge>
    )
  }
  if (isSample || dataSource === 'sample_preset') {
    return (
      <Badge variant="warning" size="sm" dot>
        Sample scenario (labelled)
      </Badge>
    )
  }
  return (
    <Badge variant="neutral" size="sm">
      Custom inputs
    </Badge>
  )
}

export function MultiEnergyWorkbench() {
  const { data: session, status: sessionStatus } = useSession()
  const token = session?.user?.accessToken

  const [activeTab, setActiveTab] = useState<WorkbenchTab>('thermal')

  // Shared DB Environment context
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [buildings, setBuildings] = useState<Building[]>([])
  const [selectedBuildingId, setSelectedBuildingId] = useState<string>('auto')

  // ── Tab 1: Thermal 5R1C state ─────────────────────────────────────────────
  const [thermalPresetId, setThermalPresetId] = useState<string>(THERMAL_SAMPLE_PRESETS[0].id)
  const [floorAreaM2, setFloorAreaM2] = useState<string>(
    String(THERMAL_SAMPLE_PRESETS[0].payload.floor_area_m2 ?? 1200),
  )
  const [constructionClass, setConstructionClass] = useState<ConstructionClass>(
    THERMAL_SAMPLE_PRESETS[0].payload.construction_class ?? 'heavy',
  )
  const [comfortCategory, setComfortCategory] = useState<ComfortCategory>(
    THERMAL_SAMPLE_PRESETS[0].payload.comfort_category ?? 'II',
  )
  const [maxHeatKw, setMaxHeatKw] = useState<string>(
    String(THERMAL_SAMPLE_PRESETS[0].payload.max_heat_kw ?? 75),
  )
  const [heatSetpointC, setHeatSetpointC] = useState<string>(
    String(THERMAL_SAMPLE_PRESETS[0].payload.t_heat_set_c ?? 21),
  )
  const [coolSetpointC, setCoolSetpointC] = useState<string>(
    String(THERMAL_SAMPLE_PRESETS[0].payload.t_cool_set_c ?? 25),
  )
  const [thermalDtHours, setThermalDtHours] = useState<string>(
    String(THERMAL_SAMPLE_PRESETS[0].payload.dt_hours ?? 1.0),
  )
  const [thermalResult, setThermalResult] = useState<ThermalFlexResponse | null>(null)
  const [thermalLoading, setThermalLoading] = useState(false)
  const [thermalError, setThermalError] = useState<string | null>(null)

  // ── Tab 2: Sector-Coupling state ──────────────────────────────────────────
  const [sectorPresetId, setSectorPresetId] = useState<string>(SECTOR_SAMPLE_PRESETS[0].id)
  const [hydrateSectorFromDb, setHydrateSectorFromDb] = useState<boolean>(true)
  const [sectorDtHours, setSectorDtHours] = useState<string>('1')
  const [sectorBessKwh, setSectorBessKwh] = useState<string>('300')
  const [sectorHpKw, setSectorHpKw] = useState<string>('120')
  const [sectorChpKw, setSectorChpKw] = useState<string>('65')
  const [sectorResult, setSectorResult] = useState<SectorCouplingResponse | null>(null)
  const [sectorLoading, setSectorLoading] = useState(false)
  const [sectorError, setSectorError] = useState<string | null>(null)

  // ── Tab 3: 4GDH / 5GDHC District Heating state ────────────────────────────
  const [dhnPresetId, setDhnPresetId] = useState<string>(DHN_SAMPLE_PRESETS[0].id)
  const [dhnSupplyTempC, setDhnSupplyTempC] = useState<string>(
    String(DHN_SAMPLE_PRESETS[0].payload.supply_temp_c ?? 25),
  )
  const [dhnReturnTempC, setDhnReturnTempC] = useState<string>(
    String(DHN_SAMPLE_PRESETS[0].payload.return_temp_c ?? 15),
  )
  const [dhnGroundTempC, setDhnGroundTempC] = useState<string>(
    String(DHN_SAMPLE_PRESETS[0].payload.ground_temp_c ?? 10),
  )
  const [dhnConfig, setDhnConfig] = useState<PipeConfiguration>(
    DHN_SAMPLE_PRESETS[0].payload.configuration ?? 'twin',
  )
  const [compare3gdh, setCompare3gdh] = useState<boolean>(true)
  const [dhnResult, setDhnResult] = useState<DistrictHeatingResponse | null>(null)
  const [dhnLoading, setDhnLoading] = useState(false)
  const [dhnError, setDhnError] = useState<string | null>(null)

  const initialLoadedTabs = useRef<Set<WorkbenchTab>>(new Set())

  // Load user's DB environments once authenticated
  useEffect(() => {
    if (!token) return
    let active = true
    void getEnvironments(token)
      .then((list) => {
        if (active) setEnvironments(list)
      })
      .catch(() => {
        if (active) showEnvironmentsFailed()
      })
    return () => {
      active = false
    }
  }, [token])

  // Load buildings for the selected DB environment
  useEffect(() => {
    if (!token || selectedEnvId === 'none') return
    let active = true
    const envIdNum = Number(selectedEnvId)
    void getBuildings(token, envIdNum)
      .then((list) => {
        if (active) {
          setBuildings(list)
          setSelectedBuildingId('auto')
        }
      })
      .catch(() => {
        if (!active) return
        setBuildings([])
        toast.error('The buildings of this environment could not be loaded', {
          description: 'Enter the floor area by hand, or reload the page to try again.',
        })
      })
    return () => {
      active = false
    }
  }, [token, selectedEnvId])

  const handleEnvironmentChange = useCallback((nextEnvId: string) => {
    setSelectedEnvId(nextEnvId)
    if (nextEnvId === 'none') {
      setBuildings([])
      setSelectedBuildingId('auto')
    }
  }, [])

  const envIdNumeric = selectedEnvId !== 'none' ? Number(selectedEnvId) : null

  const applyThermalPreset = useCallback((presetId: string) => {
    setThermalPresetId(presetId)
    const found = THERMAL_SAMPLE_PRESETS.find((p) => p.id === presetId)
    if (!found) return
    setFloorAreaM2(String(found.payload.floor_area_m2 ?? 1200))
    setConstructionClass(found.payload.construction_class ?? 'heavy')
    setComfortCategory(found.payload.comfort_category ?? 'II')
    setMaxHeatKw(String(found.payload.max_heat_kw ?? 75))
    setHeatSetpointC(String(found.payload.t_heat_set_c ?? 21))
    setCoolSetpointC(String(found.payload.t_cool_set_c ?? 25))
    setThermalDtHours(String(found.payload.dt_hours ?? 1.0))
  }, [])

  const applySectorPreset = useCallback((presetId: string) => {
    setSectorPresetId(presetId)
    const found = SECTOR_SAMPLE_PRESETS.find((p) => p.id === presetId)
    if (!found) return
    setSectorDtHours(String(found.payload.dt_hours ?? 1))
    setSectorBessKwh(String(found.payload.bess?.capacity_kwh ?? 0))
    setSectorHpKw(String(found.payload.heat_pump?.rated_thermal_kw ?? 0))
    setSectorChpKw(String(found.payload.chp?.rated_electric_kw ?? 0))
  }, [])

  const applyDhnPreset = useCallback((presetId: string) => {
    setDhnPresetId(presetId)
    const found = DHN_SAMPLE_PRESETS.find((p) => p.id === presetId)
    if (!found) return
    setDhnSupplyTempC(String(found.payload.supply_temp_c ?? 55))
    setDhnReturnTempC(String(found.payload.return_temp_c ?? 30))
    setDhnGroundTempC(String(found.payload.ground_temp_c ?? 10))
    setDhnConfig(found.payload.configuration ?? 'twin')
  }, [])

  const runThermal = useCallback(async () => {
    if (!token) return
    setThermalLoading(true)
    setThermalError(null)
    try {
      const preset =
        THERMAL_SAMPLE_PRESETS.find((p) => p.id === thermalPresetId) ?? THERMAL_SAMPLE_PRESETS[0]
      const useDbBuilding = envIdNumeric !== null
      const payload: ThermalFlexRequest = {
        ...preset.payload,
        environment_id: envIdNumeric,
        building_id:
          useDbBuilding && selectedBuildingId !== 'auto' ? Number(selectedBuildingId) : null,
        floor_area_m2: useDbBuilding && buildings.length > 0 ? null : parseFinite(floorAreaM2, 1200),
        construction_class: constructionClass,
        comfort_category: comfortCategory,
        max_heat_kw: parseFinite(maxHeatKw, 75),
        t_heat_set_c: parseFinite(heatSetpointC, 21),
        t_cool_set_c: parseFinite(coolSetpointC, 25),
        dt_hours: parseFinite(thermalDtHours, 1.0),
        include_series: true,
        preset_label: useDbBuilding ? null : preset.label,
      }
      const res = await evaluateThermalFlex(token, payload)
      setThermalResult(res)
    } catch (err) {
      setThermalError(err instanceof Error ? err.message : 'Thermal envelope evaluation failed.')
    } finally {
      setThermalLoading(false)
    }
  }, [
    token,
    thermalPresetId,
    envIdNumeric,
    selectedBuildingId,
    buildings.length,
    floorAreaM2,
    constructionClass,
    comfortCategory,
    maxHeatKw,
    heatSetpointC,
    coolSetpointC,
    thermalDtHours,
  ])

  const runSector = useCallback(async () => {
    if (!token) return
    setSectorLoading(true)
    setSectorError(null)
    try {
      const preset =
        SECTOR_SAMPLE_PRESETS.find((p) => p.id === sectorPresetId) ?? SECTOR_SAMPLE_PRESETS[0]
      const bessCap = parseFinite(sectorBessKwh, 0)
      const hpCap = parseFinite(sectorHpKw, 0)
      const chpCap = parseFinite(sectorChpKw, 0)
      const useDbHydration = envIdNumeric !== null && hydrateSectorFromDb

      const payload: SectorCouplingRequest = {
        ...preset.payload,
        environment_id: envIdNumeric,
        dt_hours: parseFinite(sectorDtHours, 1.0),
        hydrate_from_environment: useDbHydration,
        bess: useDbHydration
          ? null
          : bessCap > 0
            ? {
                ...(preset.payload.bess ?? {
                  capacity_kwh: bessCap,
                  max_charge_kw: bessCap * 0.3,
                  max_discharge_kw: bessCap * 0.3,
                }),
                capacity_kwh: bessCap,
                max_charge_kw: Math.max(10, Math.round(bessCap * 0.3)),
                max_discharge_kw: Math.max(10, Math.round(bessCap * 0.3)),
              }
            : null,
        heat_pump: useDbHydration
          ? null
          : hpCap > 0
            ? {
                ...(preset.payload.heat_pump ?? { rated_thermal_kw: hpCap }),
                rated_thermal_kw: hpCap,
              }
            : null,
        chp: useDbHydration
          ? null
          : chpCap > 0
            ? {
                ...(preset.payload.chp ?? {
                  rated_electric_kw: chpCap,
                  eta_el: 0.35,
                  eta_th: 0.5,
                  dispatch_electric_kw: chpCap * 0.65,
                }),
                rated_electric_kw: chpCap,
                dispatch_electric_kw: Math.round(chpCap * 0.65 * 10) / 10,
              }
            : null,
        pv_generation_kw: useDbHydration ? null : preset.payload.pv_generation_kw,
        preset_label: useDbHydration ? null : preset.label,
      }
      const res = await evaluateSectorCoupling(token, payload)
      setSectorResult(res)
    } catch (err) {
      setSectorError(err instanceof Error ? err.message : 'Sector-coupling evaluation failed.')
    } finally {
      setSectorLoading(false)
    }
  }, [
    token,
    sectorPresetId,
    envIdNumeric,
    hydrateSectorFromDb,
    sectorDtHours,
    sectorBessKwh,
    sectorHpKw,
    sectorChpKw,
  ])

  const runDhn = useCallback(async () => {
    if (!token) return
    setDhnLoading(true)
    setDhnError(null)
    try {
      const preset = DHN_SAMPLE_PRESETS.find((p) => p.id === dhnPresetId) ?? DHN_SAMPLE_PRESETS[0]
      const payload: DistrictHeatingRequest = {
        ...preset.payload,
        environment_id: envIdNumeric,
        supply_temp_c: parseFinite(dhnSupplyTempC, 55),
        return_temp_c: parseFinite(dhnReturnTempC, 30),
        ground_temp_c: parseFinite(dhnGroundTempC, 10),
        configuration: dhnConfig,
        segments: preset.payload.segments.map((seg) => ({
          ...seg,
          configuration: dhnConfig,
        })),
        compare_3gdh_baseline: compare3gdh,
        include_timeseries: true,
        preset_label: envIdNumeric !== null ? null : preset.label,
      }
      const res = await evaluateDistrictHeating(token, payload)
      setDhnResult(res)
    } catch (err) {
      setDhnError(err instanceof Error ? err.message : 'District heating evaluation failed.')
    } finally {
      setDhnLoading(false)
    }
  }, [
    token,
    dhnPresetId,
    envIdNumeric,
    dhnSupplyTempC,
    dhnReturnTempC,
    dhnGroundTempC,
    dhnConfig,
    compare3gdh,
  ])

  // Auto-evaluate the active tab on first visit once JWT token is available
  useEffect(() => {
    const loadedTabs = initialLoadedTabs.current
    if (!token || loadedTabs.has(activeTab)) return
    loadedTabs.add(activeTab)
    let alive = true
    let settled = false
    if (activeTab === 'thermal') {
      void evaluateThermalFlex(token, THERMAL_SAMPLE_PRESETS[0].payload)
        .then((res) => {
          if (alive) {
            settled = true
            setThermalResult(res)
          }
        })
        .catch((err: unknown) => {
          if (alive) {
            settled = true
            setThermalError(err instanceof Error ? err.message : 'Thermal evaluation failed.')
          }
        })
    } else if (activeTab === 'sector') {
      void evaluateSectorCoupling(token, SECTOR_SAMPLE_PRESETS[0].payload)
        .then((res) => {
          if (alive) {
            settled = true
            setSectorResult(res)
          }
        })
        .catch((err: unknown) => {
          if (alive) {
            settled = true
            setSectorError(err instanceof Error ? err.message : 'Sector evaluation failed.')
          }
        })
    } else if (activeTab === 'dhn') {
      void evaluateDistrictHeating(token, DHN_SAMPLE_PRESETS[0].payload)
        .then((res) => {
          if (alive) {
            settled = true
            setDhnResult(res)
          }
        })
        .catch((err: unknown) => {
          if (alive) {
            settled = true
            setDhnError(err instanceof Error ? err.message : 'DHN evaluation failed.')
          }
        })
    }
    return () => {
      alive = false
      if (!settled) {
        loadedTabs.delete(activeTab)
      }
    }
  }, [token, activeTab])

  // ── ECharts Option 1: 5R1C Operative Temp vs EN 16798-1 Comfort Band ──────
  const thermalChartOption = useMemo<EChartsOption>(() => {
    const s = thermalResult?.series
    if (!s || s.t_op_c.length === 0) return {}
    const labels = s.t_op_c.map((_, idx) => `t+${idx + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, type: 'scroll' },
      grid: { top: 24, left: 48, right: 56, bottom: 44 },
      xAxis: { type: 'category', data: labels },
      yAxis: [
        { type: 'value', name: '°C', scale: true },
        { type: 'value', name: 'kW', scale: true },
      ],
      series: [
        {
          name: 'Operative T_op (°C)',
          type: 'line',
          smooth: true,
          data: s.t_op_c.map((v) => Number(v.toFixed(2))),
          lineStyle: { width: 2.5 },
        },
        {
          name: 'Thermal Mass T_m (°C)',
          type: 'line',
          smooth: true,
          data: s.t_m_c.map((v) => Number(v.toFixed(2))),
        },
        {
          name: 'Outdoor T_out (°C)',
          type: 'line',
          smooth: true,
          data: s.t_out_c.map((v) => Number(v.toFixed(2))),
          lineStyle: { type: 'dotted' },
        },
        {
          name: 'EN 16798 Min (°C)',
          type: 'line',
          symbol: 'none',
          data: s.comfort_min_c,
          lineStyle: { type: 'dashed', width: 1.5 },
        },
        {
          name: 'EN 16798 Max (°C)',
          type: 'line',
          symbol: 'none',
          data: s.comfort_max_c,
          lineStyle: { type: 'dashed', width: 1.5 },
        },
        {
          name: 'HVAC Power (kW)',
          type: 'bar',
          yAxisIndex: 1,
          itemStyle: { opacity: 0.35 },
          data: s.hvac_power_kw.map((v) => Number(v.toFixed(2))),
        },
      ],
    }
  }, [thermalResult])

  // ── ECharts Option 2: Stacked Sector-Coupling Flex Up / Flex Down ─────────
  const sectorChartOption = useMemo<EChartsOption>(() => {
    if (!sectorResult) return {}
    const steps = sectorResult.horizon_steps
    const labels = Array.from({ length: steps }, (_, i) => `t+${i + 1}`)
    const assets: Array<{ key: string; label: string }> = [
      { key: 'bess', label: 'BESS' },
      { key: 'heat_pump', label: 'Heat Pump' },
      { key: 'chp', label: 'CHP' },
      { key: 'p2x', label: 'P2X Electrolyser' },
      { key: 'ev', label: 'EV Smart/V2G' },
      { key: 'pv', label: 'PV Curtailment' },
    ]
    const upSeries = assets
      .filter((a) => (sectorResult.flex_by_asset[a.key]?.flex_up_kw ?? []).some((v) => v > 0))
      .map((a) => ({
        name: `${a.label} Flex Up`,
        type: 'bar' as const,
        stack: 'flex_up',
        data: (sectorResult.flex_by_asset[a.key]?.flex_up_kw ?? []).map((v) =>
          Number(v.toFixed(2)),
        ),
      }))
    const downSeries = assets
      .filter((a) => (sectorResult.flex_by_asset[a.key]?.flex_down_kw ?? []).some((v) => v > 0))
      .map((a) => ({
        name: `${a.label} Flex Down`,
        type: 'bar' as const,
        stack: 'flex_down',
        data: (sectorResult.flex_by_asset[a.key]?.flex_down_kw ?? []).map((v) =>
          Number((-v).toFixed(2)),
        ),
      }))

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0, type: 'scroll' },
      grid: { top: 24, left: 56, right: 24, bottom: 52 },
      xAxis: { type: 'category', data: labels },
      yAxis: {
        type: 'value',
        name: 'kW (+Up / -Down)',
      },
      series: [...upSeries, ...downSeries],
    }
  }, [sectorResult])

  // ── ECharts Option 3: DHN Segment Heat Loss & Hydraulic Utilization ───────
  const dhnChartOption = useMemo<EChartsOption>(() => {
    const segs = dhnResult?.segments
    if (!segs || segs.length === 0) return {}
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0, type: 'scroll' },
      grid: { top: 24, left: 56, right: 56, bottom: 44 },
      xAxis: { type: 'category', data: segs.map((s) => s.id) },
      yAxis: [
        { type: 'value', name: 'Heat Loss (kWh)' },
        { type: 'value', name: 'Limit Util. (%)', max: 120 },
      ],
      series: [
        {
          name: 'Pipe Heat Loss (kWh)',
          type: 'bar',
          yAxisIndex: 0,
          data: segs.map((s) => Number(s.total_heat_loss_kwh.toFixed(2))),
        },
        {
          name: 'Velocity Util. (%)',
          type: 'bar',
          yAxisIndex: 1,
          data: segs.map((s) =>
            Number(((100 * s.max_velocity_m_s) / s.max_velocity_limit_m_s).toFixed(1)),
          ),
        },
        {
          name: 'dP/m Util. (%)',
          type: 'bar',
          yAxisIndex: 1,
          data: segs.map((s) =>
            Number(((100 * s.max_dp_pa_per_m) / s.max_dp_limit_pa_per_m).toFixed(1)),
          ),
        },
      ],
    }
  }, [dhnResult])

  if (sessionStatus === 'loading') {
    return <MultiEnergyLoading />
  }

  return (
    <DashboardPageShell
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          eyebrow="Multi-Energy District Workbench"
          icon={<HeatPumpWorkbenchIcon />}
          title="Thermal envelope, sector coupling & district heating"
          description={MULTI_ENERGY_DESCRIPTION}
          badge={
            envIdNumeric !== null ? (
              <Badge variant="success" size="sm" dot>
                DB Hydration Active
              </Badge>
            ) : (
              <Badge variant="warning" size="sm" dot>
                Sample Presets Available
              </Badge>
            )
          }
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-56">
                <Select value={selectedEnvId} onValueChange={handleEnvironmentChange}>
                  <SelectTrigger aria-label="Select DB environment">
                    <SelectValue placeholder="Sample preset (no DB link)" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="none">No DB link (Sample presets)</SelectItem>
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
      }
    >
      {!token && (
        <Alert variant="warning">
          <AlertTitle>Sign in required</AlertTitle>
          <AlertDescription>
            Authenticate to run live multi-energy evaluations against the backend calculation
            service.
          </AlertDescription>
        </Alert>
      )}

      <Tabs
        value={activeTab}
        onValueChange={(value) => setActiveTab(value as WorkbenchTab)}
        className="flex flex-col gap-4"
      >
        <TabsList>
          <TabsTrigger value="thermal">5R1C Thermal Envelope</TabsTrigger>
          <TabsTrigger value="sector">Sector-Coupling Flex</TabsTrigger>
          <TabsTrigger value="dhn">4GDH / 5GDHC District Heating</TabsTrigger>
        </TabsList>

        {/* ── TAB 1: ISO 13790 5R1C Thermal Envelope ────────────────────────── */}
        <TabsContent value="thermal" className="flex flex-col gap-4">
          {thermalError && (
            <Alert variant="danger">
              <AlertTitle>Thermal evaluation failed</AlertTitle>
              <AlertDescription>{thermalError}</AlertDescription>
            </Alert>
          )}

          {thermalResult && (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Preheat Shift Potential"
                    value={fmtNum(thermalResult.baseline_delta.preheat_shift_kwh_th)}
                    unit="kWh_th"
                    tone="brand"
                    sublabel={`over ${fmtNum(thermalResult.baseline_delta.preheat_hours)} h`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Load Shed (Coasting)"
                    value={fmtNum(thermalResult.baseline_delta.shed_shift_kwh_th)}
                    unit="kWh_th"
                    tone="success"
                    sublabel={`${fmtNum(thermalResult.baseline_delta.coasting_hours)} h autonomy`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Time Constant"
                    value={fmtNum(thermalResult.baseline_delta.time_constant_hours)}
                    unit="hours"
                    tone="blue"
                    sublabel={`Mass: ${String(thermalResult.summary.construction_class ?? constructionClass)}`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="EN 16798 Comfort"
                    value={fmtNum(thermalResult.baseline_delta.comfort_compliance_pct)}
                    unit="%"
                    tone={
                      thermalResult.baseline_delta.comfort_compliance_pct >= 95
                        ? 'success'
                        : 'warning'
                    }
                    sublabel={`Band ${thermalResult.comfort_band.t_min_c}–${thermalResult.comfort_band.t_max_c} °C`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Baseline Heating"
                    value={fmtNum(thermalResult.baseline_delta.baseline_heating_kwh_th)}
                    unit="kWh_th"
                    tone="yellow"
                    sublabel={
                      thermalResult.baseline_delta.energy_balance_reconciled
                        ? 'Energy reconciled'
                        : 'Check residual'
                    }
                  />
                </CardContent>
              </Card>
            </div>
          )}

          <div className="grid gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
            <Card rounded="xl">
              <CardHeader>
                <CardTitle>5R1C Envelope Parameters</CardTitle>
                <CardDescription>
                  Inputs in kW &amp; hours are converted explicitly to W &amp; dt_seconds in the
                  backend service.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                <Field>
                  <FieldLabel>Sample scenario preset</FieldLabel>
                  <Select value={thermalPresetId} onValueChange={applyThermalPreset}>
                    <SelectTrigger aria-label="Select thermal sample preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {THERMAL_SAMPLE_PRESETS.map((p) => (
                        <SelectItem key={p.id} value={p.id}>
                          {p.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                {envIdNumeric !== null && buildings.length > 0 && (
                  <Field>
                    <FieldLabel>DB Building (hydrates floor area)</FieldLabel>
                    <Select value={selectedBuildingId} onValueChange={setSelectedBuildingId}>
                      <SelectTrigger aria-label="Select building">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="auto">First building in environment</SelectItem>
                        {buildings.map((b) => (
                          <SelectItem key={b.id} value={String(b.id)}>
                            {b.name} ({fmtNum(b.floor_area_m2, 0)} m²)
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </Field>
                )}

                <div className="grid grid-cols-2 gap-3">
                  <Field>
                    <FieldLabel>Floor area (m²)</FieldLabel>
                    <Input
                      type="number"
                      min={10}
                      value={floorAreaM2}
                      onChange={(e) => setFloorAreaM2(e.target.value)}
                      disabled={envIdNumeric !== null && buildings.length > 0}
                    />
                  </Field>
                  <Field>
                    <FieldLabel>Max heat (kW)</FieldLabel>
                    <Input
                      type="number"
                      min={1}
                      value={maxHeatKw}
                      onChange={(e) => setMaxHeatKw(e.target.value)}
                    />
                  </Field>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <Field>
                    <FieldLabel>Construction mass</FieldLabel>
                    <Select
                      value={constructionClass}
                      onValueChange={(v) => setConstructionClass(v as ConstructionClass)}
                    >
                      <SelectTrigger aria-label="Construction class">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="very_light">Very light</SelectItem>
                        <SelectItem value="light">Light</SelectItem>
                        <SelectItem value="medium">Medium</SelectItem>
                        <SelectItem value="heavy">Heavy</SelectItem>
                        <SelectItem value="very_heavy">Very heavy</SelectItem>
                      </SelectContent>
                    </Select>
                  </Field>
                  <Field>
                    <FieldLabel>EN 16798 category</FieldLabel>
                    <Select
                      value={comfortCategory}
                      onValueChange={(v) => setComfortCategory(v as ComfortCategory)}
                    >
                      <SelectTrigger aria-label="Comfort category">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="I">Category I (21–25.5 °C)</SelectItem>
                        <SelectItem value="II">Category II (20–26 °C)</SelectItem>
                        <SelectItem value="III">Category III (18–27 °C)</SelectItem>
                        <SelectItem value="IV">Category IV (17–28 °C)</SelectItem>
                      </SelectContent>
                    </Select>
                  </Field>
                </div>

                <div className="grid grid-cols-3 gap-2">
                  <Field>
                    <FieldLabel>Heat set (°C)</FieldLabel>
                    <Input
                      type="number"
                      step={0.5}
                      value={heatSetpointC}
                      onChange={(e) => setHeatSetpointC(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel>Cool set (°C)</FieldLabel>
                    <Input
                      type="number"
                      step={0.5}
                      value={coolSetpointC}
                      onChange={(e) => setCoolSetpointC(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel>dt (hours)</FieldLabel>
                    <Input
                      type="number"
                      step={0.25}
                      min={0.25}
                      value={thermalDtHours}
                      onChange={(e) => setThermalDtHours(e.target.value)}
                    />
                  </Field>
                </div>

                <Button
                  type="button"
                  onClick={() => void runThermal()}
                  disabled={!token || thermalLoading}
                  className="mt-1 w-full"
                >
                  {thermalLoading ? (
                    <>
                      <Spinner size="xs" aria-hidden="true" />
                      Evaluating 5R1C envelope...
                    </>
                  ) : (
                    'Run 5R1C Thermal Assessment'
                  )}
                </Button>

                {thermalResult && (
                  <div className="flex flex-col gap-1.5 border-t border-(--border-subtle) pt-3">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <DataSourceBadge
                        dataSource={thermalResult.data_source}
                        isSample={thermalResult.is_sample}
                        environmentName={thermalResult.environment_name}
                      />
                      <Badge variant="outline" size="xs" mono>
                        {fmtNum(thermalResult.unit_conversions.max_heat_kw, 1)} kW →{' '}
                        {fmtNum(thermalResult.unit_conversions.max_heat_w, 0)} W
                      </Badge>
                    </div>
                    {thermalResult.hydration_notes.map((note, idx) => (
                      <Text key={idx} as="p" size="xs" tone="soft">
                        {note}
                      </Text>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>

            <ChartCard
              title="Indoor Operative Temperature vs EN 16798-1 Comfort Band"
              description="Crank-Nicolson 5R1C trajectory (operative, thermal mass, outdoor °C) with baseline HVAC power (kW)."
              height={400}
              loading={thermalLoading}
              empty={!thermalResult}
              actions={
                thermalResult ? (
                  <DataSourceBadge
                    dataSource={thermalResult.data_source}
                    isSample={thermalResult.is_sample}
                    environmentName={thermalResult.environment_name}
                  />
                ) : undefined
              }
            >
              <EChartsBase option={thermalChartOption} height={380} />
            </ChartCard>
          </div>
        </TabsContent>

        {/* ── TAB 2: Multi-Carrier Sector-Coupling Flexibility ──────────────── */}
        <TabsContent value="sector" className="flex flex-col gap-4">
          {sectorError && (
            <Alert variant="danger">
              <AlertTitle>Sector-coupling evaluation failed</AlertTitle>
              <AlertDescription>{sectorError}</AlertDescription>
            </Alert>
          )}

          {sectorResult && (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Grid Import Delta"
                    value={fmtSigned(sectorResult.baseline_delta.grid_import_delta_kwh, 1)}
                    unit="kWh"
                    tone={
                      sectorResult.baseline_delta.grid_import_delta_kwh <= 0 ? 'success' : 'warning'
                    }
                    sublabel={`vs ${fmtNum(sectorResult.baseline_delta.uncoupled_grid_import_kwh)} kWh uncoupled`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Self-Consumption Delta"
                    value={fmtSigned(sectorResult.baseline_delta.self_consumption_delta_pct, 1)}
                    unit="% pts"
                    tone={
                      sectorResult.baseline_delta.self_consumption_delta_pct >= 0
                        ? 'success'
                        : 'warning'
                    }
                    sublabel={`Coupled: ${fmtNum(sectorResult.baseline_delta.coupled_self_consumption_pct)}%`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Thermal Demand Served"
                    value={fmtSigned(sectorResult.baseline_delta.thermal_served_gain_kwh, 1)}
                    unit="kWh_th"
                    tone="brand"
                    sublabel="vs uncoupled electricity-only"
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Peak Upward Flex"
                    value={fmtNum(sectorResult.baseline_delta.peak_flex_up_kw)}
                    unit="kW"
                    tone="blue"
                    sublabel={`${fmtNum(sectorResult.baseline_delta.total_flex_up_kwh)} kWh horizon`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Peak Downward Flex"
                    value={fmtNum(sectorResult.baseline_delta.peak_flex_down_kw)}
                    unit="kW"
                    tone="violet"
                    sublabel={
                      sectorResult.baseline_delta.energy_conserved
                        ? 'All carriers conserved'
                        : 'Check balance'
                    }
                  />
                </CardContent>
              </Card>
            </div>
          )}

          <div className="grid gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
            <Card rounded="xl">
              <CardHeader>
                <CardTitle>Sector-Coupling Fleet</CardTitle>
                <CardDescription>
                  Compares coupled electricity + thermal + H2 assets against an uncoupled
                  electricity-only baseline.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                <Field>
                  <FieldLabel>Sample scenario preset</FieldLabel>
                  <Select value={sectorPresetId} onValueChange={applySectorPreset}>
                    <SelectTrigger aria-label="Select sector-coupling preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {SECTOR_SAMPLE_PRESETS.map((p) => (
                        <SelectItem key={p.id} value={p.id}>
                          {p.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                {envIdNumeric !== null && (
                  <Switch
                    checked={hydrateSectorFromDb}
                    onCheckedChange={setHydrateSectorFromDb}
                    label="Hydrate PV/BESS/HP/CHP/EV from DB environment"
                  />
                )}

                <div className="grid grid-cols-2 gap-3">
                  <Field>
                    <FieldLabel>BESS capacity (kWh)</FieldLabel>
                    <Input
                      type="number"
                      min={0}
                      value={sectorBessKwh}
                      onChange={(e) => setSectorBessKwh(e.target.value)}
                      disabled={envIdNumeric !== null && hydrateSectorFromDb}
                    />
                  </Field>
                  <Field>
                    <FieldLabel>Heat Pump (kW_th)</FieldLabel>
                    <Input
                      type="number"
                      min={0}
                      value={sectorHpKw}
                      onChange={(e) => setSectorHpKw(e.target.value)}
                      disabled={envIdNumeric !== null && hydrateSectorFromDb}
                    />
                  </Field>
                </div>

                <div className="grid grid-cols-2 gap-3">
                  <Field>
                    <FieldLabel>CHP rating (kW_el)</FieldLabel>
                    <Input
                      type="number"
                      min={0}
                      value={sectorChpKw}
                      onChange={(e) => setSectorChpKw(e.target.value)}
                      disabled={envIdNumeric !== null && hydrateSectorFromDb}
                    />
                  </Field>
                  <Field>
                    <FieldLabel>Step dt (hours)</FieldLabel>
                    <Input
                      type="number"
                      step={0.25}
                      min={0.25}
                      value={sectorDtHours}
                      onChange={(e) => setSectorDtHours(e.target.value)}
                    />
                  </Field>
                </div>

                <Button
                  type="button"
                  onClick={() => void runSector()}
                  disabled={!token || sectorLoading}
                  className="mt-1 w-full"
                >
                  {sectorLoading ? (
                    <>
                      <Spinner size="xs" aria-hidden="true" />
                      Evaluating cross-carrier flex...
                    </>
                  ) : (
                    'Run Sector-Coupling Analysis'
                  )}
                </Button>

                {sectorResult && (
                  <div className="flex flex-col gap-1.5 border-t border-(--border-subtle) pt-3">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <DataSourceBadge
                        dataSource={sectorResult.data_source}
                        isSample={sectorResult.is_sample}
                        environmentName={sectorResult.environment_name}
                      />
                      {sectorResult.active_subsystems.map((sub) => (
                        <Badge key={sub} variant="outline" size="xs">
                          {sub}
                        </Badge>
                      ))}
                    </div>
                    {sectorResult.hydration_notes.map((note, idx) => (
                      <Text key={idx} as="p" size="xs" tone="soft">
                        {note}
                      </Text>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>

            <ChartCard
              title="Grid-centric flexibility envelopes by asset carrier"
              description="Positive bars show upward flexibility (+kW export / load reduction); negative bars show downward flexibility (-kW absorption / curtailment)."
              height={400}
              loading={sectorLoading}
              empty={!sectorResult}
              actions={
                sectorResult ? (
                  <DataSourceBadge
                    dataSource={sectorResult.data_source}
                    isSample={sectorResult.is_sample}
                    environmentName={sectorResult.environment_name}
                  />
                ) : undefined
              }
            >
              <EChartsBase option={sectorChartOption} height={380} />
            </ChartCard>
          </div>
        </TabsContent>

        {/* ── TAB 3: 4GDH / 5GDHC District Heating Network ─────────────────── */}
        <TabsContent value="dhn" className="flex flex-col gap-4">
          {dhnError && (
            <Alert variant="danger">
              <AlertTitle>District heating evaluation failed</AlertTitle>
              <AlertDescription>{dhnError}</AlertDescription>
            </Alert>
          )}

          {dhnResult && (
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Network Generation"
                    value={dhnResult.baseline_delta.network_generation}
                    tone={
                      dhnResult.baseline_delta.network_generation === '5GDHC'
                        ? 'success'
                        : 'brand'
                    }
                    sublabel={`vs ${dhnResult.baseline_delta.baseline_generation} (${dhnResult.baseline_delta.baseline_supply_temp_c}/${dhnResult.baseline_delta.baseline_return_temp_c} °C)`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Heat Loss Reduction"
                    value={fmtNum(dhnResult.baseline_delta.heat_loss_reduction_kwh)}
                    unit="kWh"
                    delta={Number(dhnResult.baseline_delta.heat_loss_reduction_pct.toFixed(1))}
                    tone="success"
                    sublabel="saved vs 3GDH baseline"
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Thermal Efficiency"
                    value={fmtNum(dhnResult.kpis.thermal_efficiency_pct)}
                    unit="%"
                    tone="blue"
                    sublabel={`Delta: ${fmtSigned(dhnResult.baseline_delta.thermal_efficiency_delta_pct, 2, '% pts')}`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Pump Energy Delta"
                    value={fmtSigned(dhnResult.baseline_delta.pump_energy_delta_kwh, 2)}
                    unit="kWh"
                    tone={
                      dhnResult.baseline_delta.pump_energy_delta_kwh <= 0 ? 'success' : 'warning'
                    }
                    sublabel={`Candidate: ${fmtNum(dhnResult.baseline_delta.candidate_pump_energy_kwh, 2)} kWh`}
                  />
                </CardContent>
              </Card>
              <Card rounded="xl">
                <CardContent className="p-4">
                  <CardStat
                    label="Hydraulics & Balance"
                    value={dhnResult.hydraulic_compliant ? 'Compliant' : 'Bottleneck'}
                    tone={dhnResult.hydraulic_compliant ? 'success' : 'danger'}
                    sublabel={
                      dhnResult.energy_reconciled
                        ? `${dhnResult.bottleneck_segments.length} bottleneck(s)`
                        : 'Check residual'
                    }
                  />
                </CardContent>
              </Card>
            </div>
          )}

          <div className="grid gap-4 lg:grid-cols-[340px_minmax(0,1fr)]">
            <Card rounded="xl">
              <CardHeader>
                <CardTitle>EN 13941 Pipe &amp; Temperature Setup</CardTitle>
                <CardDescription>
                  Evaluates buried pipe heat losses and Darcy-Weisbach hydraulics vs an 80/50 °C
                  3GDH reference.
                </CardDescription>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                <Field>
                  <FieldLabel>Sample loop preset</FieldLabel>
                  <Select value={dhnPresetId} onValueChange={applyDhnPreset}>
                    <SelectTrigger aria-label="Select DHN sample preset">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {DHN_SAMPLE_PRESETS.map((p) => (
                        <SelectItem key={p.id} value={p.id}>
                          {p.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </Field>

                <div className="grid grid-cols-3 gap-2">
                  <Field>
                    <FieldLabel>Supply (°C)</FieldLabel>
                    <Input
                      type="number"
                      value={dhnSupplyTempC}
                      onChange={(e) => setDhnSupplyTempC(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel>Return (°C)</FieldLabel>
                    <Input
                      type="number"
                      value={dhnReturnTempC}
                      onChange={(e) => setDhnReturnTempC(e.target.value)}
                    />
                  </Field>
                  <Field>
                    <FieldLabel>Ground (°C)</FieldLabel>
                    <Input
                      type="number"
                      value={dhnGroundTempC}
                      onChange={(e) => setDhnGroundTempC(e.target.value)}
                    />
                  </Field>
                </div>

                <Field>
                  <FieldLabel>Pipe trench configuration</FieldLabel>
                  <Select
                    value={dhnConfig}
                    onValueChange={(v) => setDhnConfig(v as PipeConfiguration)}
                  >
                    <SelectTrigger aria-label="Pipe configuration">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="twin">Twin pipe (shared PUR casing)</SelectItem>
                      <SelectItem value="single_pair">Single pair (separate trenches)</SelectItem>
                    </SelectContent>
                  </Select>
                </Field>

                <Switch
                  checked={compare3gdh}
                  onCheckedChange={setCompare3gdh}
                  label="Compare vs 3GDH 80/50 °C reference baseline"
                />

                <Button
                  type="button"
                  onClick={() => void runDhn()}
                  disabled={!token || dhnLoading}
                  className="mt-1 w-full"
                >
                  {dhnLoading ? (
                    <>
                      <Spinner size="xs" aria-hidden="true" />
                      Evaluating DHN hydraulics...
                    </>
                  ) : (
                    'Run District Heating Analysis'
                  )}
                </Button>

                {dhnResult && (
                  <div className="flex flex-col gap-1.5 border-t border-(--border-subtle) pt-3">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <DataSourceBadge
                        dataSource={dhnResult.data_source}
                        isSample={dhnResult.is_sample}
                        environmentName={dhnResult.environment_name}
                      />
                      <Badge variant="brand" size="xs">
                        {dhnResult.kpis.network_generation}
                      </Badge>
                    </div>
                    {dhnResult.hydration_notes.map((note, idx) => (
                      <Text key={idx} as="p" size="xs" tone="soft">
                        {note}
                      </Text>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>

            <ChartCard
              title="Segment Heat Loss & Hydraulic Limit Utilization"
              description="Per-pipe EN 13941 heat losses (kWh) alongside peak velocity and pressure-gradient utilization (%)."
              height={400}
              loading={dhnLoading}
              empty={!dhnResult}
              actions={
                dhnResult ? (
                  <Badge variant={dhnResult.hydraulic_compliant ? 'success' : 'danger'} size="sm">
                    {dhnResult.hydraulic_compliant ? 'Hydraulics OK' : 'Violation Detected'}
                  </Badge>
                ) : undefined
              }
            >
              <EChartsBase option={dhnChartOption} height={380} />
            </ChartCard>
          </div>

          {dhnResult && (
            <Card rounded="xl">
              <CardHeader>
                <CardTitle>Pipe Segment Diagnostics</CardTitle>
                <CardDescription>
                  Peak thermal flow, EN 13941 distribution loss, velocity, and pressure drop per
                  segment.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Segment</TableHead>
                      <TableHead>Route</TableHead>
                      <TableHead>Length (m)</TableHead>
                      <TableHead>DN Inner (mm)</TableHead>
                      <TableHead>Heat Loss (kWh)</TableHead>
                      <TableHead>Max Velocity (m/s)</TableHead>
                      <TableHead>Max dP (Pa/m)</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {dhnResult.segments.map((seg) => {
                      const violated = seg.velocity_violation || seg.pressure_gradient_violation
                      return (
                        <TableRow key={seg.id}>
                          <TableCell className="font-medium">{seg.id}</TableCell>
                          <TableCell>
                            {seg.from_node} → {seg.to_node}
                          </TableCell>
                          <TableCell>{fmtNum(seg.length_m, 0)}</TableCell>
                          <TableCell>{fmtNum(seg.inner_diameter_m * 1000, 0)}</TableCell>
                          <TableCell>{fmtNum(seg.total_heat_loss_kwh, 2)}</TableCell>
                          <TableCell>
                            {fmtNum(seg.max_velocity_m_s, 2)} /{' '}
                            {fmtNum(seg.max_velocity_limit_m_s, 1)}
                          </TableCell>
                          <TableCell>
                            {fmtNum(seg.max_dp_pa_per_m, 1)} /{' '}
                            {fmtNum(seg.max_dp_limit_pa_per_m, 0)}
                          </TableCell>
                          <TableCell>
                            <Badge variant={violated ? 'danger' : 'success'} size="xs">
                              {violated ? 'Bottleneck' : 'Compliant'}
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
      </Tabs>
    </DashboardPageShell>
  )
}
