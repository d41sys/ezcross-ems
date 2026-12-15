'use client'

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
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
  EnvironmentsIcon,
  Field,
  FieldLabel,
  FlameWorkbenchIcon,
  HeatPumpWorkbenchIcon,
  Input,
  PageHeader,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  SunWorkbenchIcon,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
  Text,
} from '@/components/ui'
import { colorRamp, useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import { getEnvironments, type Environment } from '@/lib/api/environments'
import {
  buildGeothermalOrcPreset,
  buildGreenhouseHubPreset,
  buildSolarPtesPreset,
  buildWteBiomassChpPreset,
  runGeothermalOrcDispatch,
  runGreenhouseHubSimulation,
  runSolarPtesDispatch,
  runWteBiomassChpDispatch,
  type GeothermalOrcResponse,
  type GreenhouseHubResponse,
  type HydratedEnvironmentInfo,
  type SolarPtesResponse,
  type WteBiomassChpResponse,
} from '@/lib/api/renewable-thermal-hubs'

type HubTab = 'solar-ptes' | 'geothermal-orc' | 'wte-biomass-chp' | 'greenhouse-hub'

const NONE_ENV = '__none__'

function formatNum(value: number | undefined | null, digits = 1): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  return value.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function isAbortError(err: unknown): boolean {
  return err instanceof Error && err.name === 'AbortError'
}

function ProvenanceBanner({ info }: { info: HydratedEnvironmentInfo | null }) {
  if (!info) return null
  const overrideEntries = Object.entries(info.applied_overrides)
  return (
    <Alert variant="info" size="compact">
      <AlertTitle>
        Hydrated from environment: {info.environment_name} ({info.country})
      </AlertTitle>
      <AlertDescription>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          {info.unit_conversions ? (
            <Badge variant="brand" size="sm">
              Converted kW → {info.unit_conversions.target_power_unit} (÷{info.unit_conversions.kw_to_mw_divisor})
            </Badge>
          ) : null}
          {overrideEntries.length > 0 ? (
            overrideEntries.map(([key, detail]) => (
              <Badge key={key} variant="outline" size="sm">
                {key}: {formatNum(detail.value, 2)} {detail.unit}
              </Badge>
            ))
          ) : (
            <Text as="span" size="xs" tone="soft">
              No matching thermal assets in this environment — baseline preset parameters retained.
            </Text>
          )}
        </div>
      </AlertDescription>
    </Alert>
  )
}

export function RenewableThermalHubsWorkbench() {
  const { data: session } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<HubTab>('solar-ptes')
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>(NONE_ENV)
  const environmentIdNum = selectedEnvId !== NONE_ENV ? Number(selectedEnvId) : undefined

  // Tab 1: Solar Thermal PTES state
  const [solarAreaM2, setSolarAreaM2] = useState('6500')
  const [ptesVolumeM3, setPtesVolumeM3] = useState('25000')
  const [ptesMaxPowerKw, setPtesMaxPowerKw] = useState('2500')
  const [solarHpKw, setSolarHpKw] = useState('600')
  const [solarResult, setSolarResult] = useState<SolarPtesResponse | null>(null)
  const [solarLoading, setSolarLoading] = useState(false)
  const [solarError, setSolarError] = useState<string | null>(null)

  // Tab 2: Deep Geothermal ORC state
  const [geoMode, setGeoMode] = useState<'parallel' | 'series'>('parallel')
  const [geoProdTempC, setGeoProdTempC] = useState('138')
  const [geoFlowM3H, setGeoFlowM3H] = useState('220')
  const [geoTesMwh, setGeoTesMwh] = useState('80')
  const [geoResult, setGeoResult] = useState<GeothermalOrcResponse | null>(null)
  const [geoLoading, setGeoLoading] = useState(false)
  const [geoError, setGeoError] = useState<string | null>(null)

  // Tab 3: WtE / Biomass CHP state
  const [wteMoisture, setWteMoisture] = useState('0.36')
  const [wteEtsEur, setWteEtsEur] = useState('82')
  const [wteFuelMaxMw, setWteFuelMaxMw] = useState('58')
  const [wteTesMwh, setWteTesMwh] = useState('110')
  const [wteResult, setWteResult] = useState<WteBiomassChpResponse | null>(null)
  const [wteLoading, setWteLoading] = useState(false)
  const [wteError, setWteError] = useState<string | null>(null)

  // Tab 4: Greenhouse Hub state
  const [ghAreaM2, setGhAreaM2] = useState('10000')
  const [ghDliTarget, setGhDliTarget] = useState('16')
  const [ghChpKw, setGhChpKw] = useState('1000')
  const [ghBufferKwh, setGhBufferKwh] = useState('5500')
  const [ghResult, setGhResult] = useState<GreenhouseHubResponse | null>(null)
  const [ghLoading, setGhLoading] = useState(false)
  const [ghError, setGhError] = useState<string | null>(null)

  const autoRanKeysRef = useRef<Set<string>>(new Set())

  // Load owned environments cleanly with StrictMode cancellation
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

  const executeSolarPtes = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setSolarLoading(true)
      setSolarError(null)
      try {
        const payload = buildSolarPtesPreset({
          collectorAreaM2: Math.max(0, Number(solarAreaM2) || 6500),
          ptesVolumeM3: Math.max(100, Number(ptesVolumeM3) || 25000),
          ptesMaxPowerKw: Math.max(100, Number(ptesMaxPowerKw) || 2500),
          hpMaxThermalKw: Math.max(0, Number(solarHpKw) || 600),
          environmentId: environmentIdNum,
        })
        const res = await runSolarPtesDispatch(token, payload, signal)
        if (!signal?.aborted) setSolarResult(res)
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setSolarError(err instanceof Error ? err.message : 'Solar PTES dispatch failed')
        }
      } finally {
        if (!signal?.aborted) setSolarLoading(false)
      }
    },
    [token, solarAreaM2, ptesVolumeM3, ptesMaxPowerKw, solarHpKw, environmentIdNum],
  )

  const executeGeothermalOrc = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setGeoLoading(true)
      setGeoError(null)
      try {
        const payload = buildGeothermalOrcPreset({
          cogenerationMode: geoMode,
          productionTempC: Math.min(250, Math.max(85, Number(geoProdTempC) || 138)),
          maxFlowRateM3H: Math.max(10, Number(geoFlowM3H) || 220),
          tesCapacityMwhTh: Math.max(0, Number(geoTesMwh) || 80),
          environmentId: environmentIdNum,
        })
        const res = await runGeothermalOrcDispatch(token, payload, signal)
        if (!signal?.aborted) setGeoResult(res)
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setGeoError(err instanceof Error ? err.message : 'Geothermal ORC dispatch failed')
        }
      } finally {
        if (!signal?.aborted) setGeoLoading(false)
      }
    },
    [token, geoMode, geoProdTempC, geoFlowM3H, geoTesMwh, environmentIdNum],
  )

  const executeWteChp = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setWteLoading(true)
      setWteError(null)
      try {
        const moistureRaw = Number(wteMoisture)
        const moistureSafe = Number.isFinite(moistureRaw)
          ? Math.min(0.65, Math.max(0.05, moistureRaw))
          : 0.36
        const payload = buildWteBiomassChpPreset({
          moistureFraction: moistureSafe,
          etsPriceEurPerTonne: Math.max(0, Number(wteEtsEur) || 82),
          fuelMaxMw: Math.max(15, Number(wteFuelMaxMw) || 58),
          tesCapacityMwh: Math.max(0, Number(wteTesMwh) || 110),
          environmentId: environmentIdNum,
        })
        const res = await runWteBiomassChpDispatch(token, payload, signal)
        if (!signal?.aborted) setWteResult(res)
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setWteError(err instanceof Error ? err.message : 'WtE / Biomass CHP dispatch failed')
        }
      } finally {
        if (!signal?.aborted) setWteLoading(false)
      }
    },
    [token, wteMoisture, wteEtsEur, wteFuelMaxMw, wteTesMwh, environmentIdNum],
  )

  const executeGreenhouse = useCallback(
    async (signal?: AbortSignal) => {
      if (!token) return
      setGhLoading(true)
      setGhError(null)
      try {
        const payload = buildGreenhouseHubPreset({
          floorAreaM2: Math.max(500, Number(ghAreaM2) || 10000),
          dliTargetMolM2Day: Math.max(0, Number(ghDliTarget) || 16),
          chpMaxKw: Math.max(0, Number(ghChpKw) || 1000),
          bufferCapacityKwhTh: Math.max(0, Number(ghBufferKwh) || 5500),
          environmentId: environmentIdNum,
        })
        const res = await runGreenhouseHubSimulation(token, payload, signal)
        if (!signal?.aborted) setGhResult(res)
      } catch (err) {
        if (!isAbortError(err) && !signal?.aborted) {
          setGhError(err instanceof Error ? err.message : 'Greenhouse energy hub simulation failed')
        }
      } finally {
        if (!signal?.aborted) setGhLoading(false)
      }
    },
    [token, ghAreaM2, ghDliTarget, ghChpKw, ghBufferKwh, environmentIdNum],
  )

  const runnersRef = useRef({
    'solar-ptes': executeSolarPtes,
    'geothermal-orc': executeGeothermalOrc,
    'wte-biomass-chp': executeWteChp,
    'greenhouse-hub': executeGreenhouse,
  })
  useEffect(() => {
    runnersRef.current = {
      'solar-ptes': executeSolarPtes,
      'geothermal-orc': executeGeothermalOrc,
      'wte-biomass-chp': executeWteChp,
      'greenhouse-hub': executeGreenhouse,
    }
  }, [executeSolarPtes, executeGeothermalOrc, executeWteChp, executeGreenhouse])

  // Auto-run active tab cleanly on mount, tab change, or environment change (StrictMode-safe)
  useEffect(() => {
    if (!token) return
    const ranKeys = autoRanKeysRef.current
    const runKey = `${activeTab}:${selectedEnvId}`
    if (ranKeys.has(runKey)) return

    const controller = new AbortController()
    let completed = false
    ranKeys.add(runKey)

    void runnersRef.current[activeTab](controller.signal).then(() => {
      if (!controller.signal.aborted) {
        completed = true
      }
    })

    return () => {
      controller.abort()
      // Allow re-execution on StrictMode remount if aborted before finishing
      if (!completed) {
        ranKeys.delete(runKey)
      }
    }
  }, [token, activeTab, selectedEnvId])

  // ── Charts ─────────────────────────────────────────────────────────────────

  const solarDispatchChart = useMemo<EChartsOption>(() => {
    const dispatch = solarResult?.dispatch
    if (!dispatch) return {}
    const solarUsed = Array.isArray(dispatch.solar_used_kw) ? dispatch.solar_used_kw : []
    const ptesDischarge = Array.isArray(dispatch.ptes_discharge_kw) ? dispatch.ptes_discharge_kw : []
    const hpThermal = Array.isArray(dispatch.hp_thermal_kw) ? dispatch.hp_thermal_kw : []
    const backupThermal = Array.isArray(dispatch.backup_thermal_kw) ? dispatch.backup_thermal_kw : []
    const socKwh = Array.isArray(dispatch.soc_kwh) ? dispatch.soc_kwh : []
    const n = Math.max(
      solarUsed.length,
      ptesDischarge.length,
      hpThermal.length,
      backupThermal.length,
    )
    if (n === 0) return {}
    const hours = Array.from({ length: n }, (_, i) => `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 42 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'kW_th' },
        { type: 'value', name: 'SoC (MWh)' },
      ],
      series: [
        {
          name: 'Solar Used',
          type: 'bar',
          stack: 'supply',
          data: solarUsed,
          itemStyle: { color: chartTheme.node.pv },
        },
        {
          name: 'PTES Discharge',
          type: 'bar',
          stack: 'supply',
          data: ptesDischarge,
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Booster HP',
          type: 'bar',
          stack: 'supply',
          data: hpThermal,
          itemStyle: { color: chartTheme.node.heatPump },
        },
        {
          name: 'Backup Boiler',
          type: 'bar',
          stack: 'supply',
          data: backupThermal,
          itemStyle: { color: chartTheme.node.boiler },
        },
        {
          name: 'PTES SoC (MWh)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          data: socKwh.slice(0, n).map((v) => Math.round((v / 1000) * 100) / 100),
          lineStyle: { color: chartTheme.accent, width: 2 },
        },
      ],
    }
  }, [solarResult, chartTheme])

  const solarStratifiedChart = useMemo<EChartsOption>(() => {
    const layers = solarResult?.stratified_ptes?.layer_temperatures_c
    if (!Array.isArray(layers) || layers.length === 0) return {}
    const numLayers = Array.isArray(layers[0]) ? layers[0].length : 0
    if (numLayers === 0) return {}
    const n = layers.length
    const hours = Array.from({ length: n }, (_, i) => `H${i}`)
    const thermalPalette = [
      chartTheme.status.red,
      chartTheme.status.orange,
      chartTheme.status.yellow,
      chartTheme.status.aqua,
      chartTheme.status.cyan,
      chartTheme.status.blue,
    ]
    const colors =
      numLayers <= thermalPalette.length
        ? Array.from({ length: numLayers }, (_, idx) => {
            if (numLayers === 1) return thermalPalette[0]
            const mapped = Math.round((idx * (thermalPalette.length - 1)) / (numLayers - 1))
            return thermalPalette[mapped] ?? chartTheme.series[idx % chartTheme.series.length]
          })
        : colorRamp(chartTheme.status.red, chartTheme.status.blue, numLayers)

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 24, bottom: 48 },
      xAxis: { type: 'category', data: hours },
      yAxis: { type: 'value', name: '°C', scale: true },
      series: Array.from({ length: numLayers }, (_, layerIdx) => {
        const label =
          layerIdx === 0
            ? 'Layer 1 (Top / Hot)'
            : layerIdx === numLayers - 1
              ? `Layer ${numLayers} (Bottom / Cold)`
              : `Layer ${layerIdx + 1}`
        const lineColor = colors[layerIdx] ?? chartTheme.series[layerIdx % chartTheme.series.length]
        return {
          name: label,
          type: 'line' as const,
          smooth: true,
          showSymbol: false,
          data: layers.map((row) =>
            typeof row?.[layerIdx] === 'number' && Number.isFinite(row[layerIdx])
              ? Math.round(row[layerIdx] * 100) / 100
              : 0,
          ),
          lineStyle: { color: lineColor, width: 2 },
          itemStyle: { color: lineColor },
        }
      }),
    }
  }, [solarResult, chartTheme])

  const geoThermalChart = useMemo<EChartsOption>(() => {
    const dispatch = geoResult?.optimized?.dispatch
    if (!dispatch) return {}
    const n = dispatch.geothermal_heat_mw_th.length
    const hours = Array.from({ length: n }, (_, i) => `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 52, bottom: 42 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'MW_th' },
        { type: 'value', name: 'TES SoC (MWh)' },
      ],
      series: [
        {
          name: 'Geothermal Heat',
          type: 'bar',
          stack: 'heat',
          data: dispatch.geothermal_heat_mw_th,
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'TES Discharge',
          type: 'bar',
          stack: 'heat',
          data: dispatch.tes_discharge_mw_th,
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Aux HP',
          type: 'bar',
          stack: 'heat',
          data: dispatch.aux_hp_heat_mw_th,
          itemStyle: { color: chartTheme.status.indigo },
        },
        {
          name: 'Aux Boiler',
          type: 'bar',
          stack: 'heat',
          data: dispatch.aux_boiler_heat_mw_th,
          itemStyle: { color: chartTheme.node.boiler },
        },
        {
          name: 'TES SoC',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          data: dispatch.soc_mwh_th.slice(0, n),
          lineStyle: { color: chartTheme.accent, width: 2 },
        },
      ],
    }
  }, [geoResult, chartTheme])

  const geoElectricChart = useMemo<EChartsOption>(() => {
    const dispatch = geoResult?.optimized?.dispatch
    if (!dispatch) return {}
    const n = dispatch.orc_gross_mw_e.length
    const hours = Array.from({ length: n }, (_, i) => `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 52, bottom: 42 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'MW_e' },
        { type: 'value', name: 'Reinjection (°C)' },
      ],
      series: [
        {
          name: 'ORC Gross Power',
          type: 'line',
          smooth: true,
          showSymbol: false,
          areaStyle: { color: withAlpha(chartTheme.status.green, 0.2) },
          lineStyle: { color: chartTheme.status.green, width: 2 },
          data: dispatch.orc_gross_mw_e,
        },
        {
          name: 'ESP Parasitic Load',
          type: 'line',
          smooth: true,
          showSymbol: false,
          lineStyle: { color: chartTheme.status.orange, width: 2 },
          data: dispatch.esp_power_mw_e,
        },
        {
          name: 'Reinjection Temp',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: chartTheme.status.violet, type: 'dashed', width: 2 },
          data: dispatch.reinjection_temp_c,
        },
      ],
    }
  }, [geoResult, chartTheme])

  const wteHeatChart = useMemo<EChartsOption>(() => {
    const dispatch = wteResult?.dispatch
    if (!dispatch) return {}
    const extractionHeat = Array.isArray(dispatch.chp_extraction_heat_mw)
      ? dispatch.chp_extraction_heat_mw
      : []
    const bypassHeat = Array.isArray(dispatch.chp_bypass_heat_mw)
      ? dispatch.chp_bypass_heat_mw
      : []
    const directCondHeat = Array.isArray(dispatch.direct_condensation_heat_mw)
      ? dispatch.direct_condensation_heat_mw
      : []
    const hpHeat = Array.isArray(dispatch.hp_heat_mw) ? dispatch.hp_heat_mw : []
    const auxBoilerHeat = Array.isArray(dispatch.aux_boiler_heat_mw)
      ? dispatch.aux_boiler_heat_mw
      : []
    const tesSoc = Array.isArray(dispatch.tes_soc_mwh) ? dispatch.tes_soc_mwh : []
    const n = Math.max(
      extractionHeat.length,
      bypassHeat.length,
      directCondHeat.length,
      hpHeat.length,
      auxBoilerHeat.length,
    )
    if (n === 0) return {}
    const hours = Array.from({ length: n }, (_, i) => `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 52, bottom: 48 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'MW_th' },
        { type: 'value', name: 'TES SoC (MWh)' },
      ],
      series: [
        {
          name: 'CHP Extraction Heat',
          type: 'bar',
          stack: 'wte-heat',
          data: extractionHeat,
          itemStyle: { color: chartTheme.status.orange },
        },
        {
          name: 'CHP Turbine Bypass',
          type: 'bar',
          stack: 'wte-heat',
          data: bypassHeat,
          itemStyle: { color: chartTheme.status.yellow },
        },
        {
          name: 'Flue-Gas Condensation',
          type: 'bar',
          stack: 'wte-heat',
          data: directCondHeat,
          itemStyle: { color: chartTheme.status.emerald },
        },
        {
          name: 'Condensation HP',
          type: 'bar',
          stack: 'wte-heat',
          data: hpHeat,
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Aux Boiler',
          type: 'bar',
          stack: 'wte-heat',
          data: auxBoilerHeat,
          itemStyle: { color: chartTheme.status.red },
        },
        {
          name: 'TES SoC',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          data: tesSoc.slice(0, n),
          lineStyle: { color: chartTheme.accent, width: 2 },
        },
      ],
    }
  }, [wteResult, chartTheme])

  const wteElectricChart = useMemo<EChartsOption>(() => {
    const chpElectric = Array.isArray(wteResult?.dispatch?.chp_electric_mw)
      ? wteResult.dispatch.chp_electric_mw
      : []
    const hpCop = Array.isArray(wteResult?.thermodynamics?.hp_cop)
      ? wteResult.thermodynamics.hp_cop
      : []
    const n = Math.max(chpElectric.length, hpCop.length)
    if (n === 0) return {}
    const hours = Array.from({ length: n }, (_, i) => `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 52, bottom: 42 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'MW_e' },
        { type: 'value', name: 'HP COP' },
      ],
      series: [
        {
          name: 'CHP Electricity Output',
          type: 'line',
          smooth: true,
          showSymbol: false,
          areaStyle: { color: withAlpha(chartTheme.status.indigo, 0.18) },
          lineStyle: { color: chartTheme.status.indigo, width: 2 },
          data: chpElectric,
        },
        {
          name: 'Flue-Gas HP COP',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          lineStyle: { color: chartTheme.status.aqua, width: 2 },
          data: hpCop,
        },
      ],
    }
  }, [wteResult, chartTheme])

  const ghThermalChart = useMemo<EChartsOption>(() => {
    if (!ghResult) return {}
    const ts = ghResult.flexible.timeseries
    const n = ts.heat_demand_kw.length
    const hours = Array.from({ length: n }, (_, i) => `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 52, bottom: 42 },
      xAxis: { type: 'category', data: hours },
      yAxis: [
        { type: 'value', name: 'kW_th' },
        { type: 'value', name: 'Buffer SoC (%)' },
      ],
      series: [
        {
          name: 'CHP Thermal',
          type: 'bar',
          stack: 'gh-heat',
          data: ts.chp_th_kw,
          itemStyle: { color: chartTheme.status.orange },
        },
        {
          name: 'Heat Pump',
          type: 'bar',
          stack: 'gh-heat',
          data: ts.hp_th_kw,
          itemStyle: { color: chartTheme.status.cyan },
        },
        {
          name: 'Aux Boiler',
          type: 'bar',
          stack: 'gh-heat',
          data: ts.aux_boiler_th_kw,
          itemStyle: { color: chartTheme.status.red },
        },
        {
          name: 'Buffer SoC (%)',
          type: 'line',
          yAxisIndex: 1,
          smooth: true,
          showSymbol: false,
          data: ts.buffer_soc.slice(0, n).map((v) => Math.round(v * 1000) / 10),
          lineStyle: { color: chartTheme.accent, width: 2 },
        },
      ],
    }
  }, [ghResult, chartTheme])

  const ghLightingChart = useMemo<EChartsOption>(() => {
    if (!ghResult) return {}
    const n = ghResult.lighting.baseline_led_kw.length
    const hours = Array.from({ length: n }, (_, i) => `H${i + 1}`)
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 52, bottom: 42 },
      xAxis: { type: 'category', data: hours },
      yAxis: { type: 'value', name: 'kW_e' },
      series: [
        {
          name: 'Baseline LED',
          type: 'line',
          step: 'middle',
          showSymbol: false,
          lineStyle: { color: chartTheme.status.gray, type: 'dashed', width: 2 },
          data: ghResult.lighting.baseline_led_kw,
        },
        {
          name: 'Price-Shifted Flexible LED',
          type: 'line',
          step: 'middle',
          showSymbol: false,
          areaStyle: { color: withAlpha(chartTheme.status.yellow, 0.2) },
          lineStyle: { color: chartTheme.status.yellow, width: 2 },
          data: ghResult.lighting.flexible_led_kw,
        },
        {
          name: 'CHP Electricity Export',
          type: 'line',
          smooth: true,
          showSymbol: false,
          lineStyle: { color: chartTheme.status.green, width: 2 },
          data: ghResult.flexible.timeseries.grid_export_kw,
        },
      ],
    }
  }, [ghResult, chartTheme])

  const activeHydration =
    activeTab === 'solar-ptes'
      ? solarResult?.hydrated_from_environment ?? null
      : activeTab === 'geothermal-orc'
        ? geoResult?.hydrated_from_environment ?? null
        : activeTab === 'wte-biomass-chp'
          ? wteResult?.hydrated_from_environment ?? null
          : ghResult?.hydrated_from_environment ?? null

  return (
    <DashboardPageShell
      spacing="default"
      header={
        <PageHeader
          eyebrow="District Thermal & Prosumer Planning"
          icon={<EnvironmentsIcon />}
          title="Renewable Thermal Hubs"
          badge={<Badge variant="warning" size="sm">Sample scenario (labelled)</Badge>}
          description="Exact convex dispatch and baseline-delta analysis for seasonal solar PTES, deep geothermal binary ORC districts, WtE/biomass CHP with flue-gas condensation, and Dutch horticultural greenhouses."
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <div className="w-64">
                <Select value={selectedEnvId} onValueChange={setSelectedEnvId}>
                  <SelectTrigger aria-label="Hydrate from environment">
                    <SelectValue placeholder="Sample scenario only" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={NONE_ENV}>Sample scenario only (no DB hydration)</SelectItem>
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
      <ProvenanceBanner info={activeHydration} />

      <Tabs value={activeTab} onValueChange={(v) => setActiveTab(v as HubTab)}>
        <TabsList>
          <TabsTrigger value="solar-ptes">
            <SunWorkbenchIcon aria-hidden="true" />
            Solar Thermal PTES
          </TabsTrigger>
          <TabsTrigger value="geothermal-orc">
            <HeatPumpWorkbenchIcon aria-hidden="true" />
            Deep Geothermal ORC
          </TabsTrigger>
          <TabsTrigger value="wte-biomass-chp">
            <FlameWorkbenchIcon aria-hidden="true" />
            WtE / Biomass CHP
          </TabsTrigger>
          <TabsTrigger value="greenhouse-hub">
            <EnvironmentsIcon aria-hidden="true" />
            Greenhouse Energy Hub
          </TabsTrigger>
        </TabsList>

        {/* ── TAB 1: SOLAR THERMAL PTES ─────────────────────────────────────── */}
        <TabsContent value="solar-ptes" className="space-y-4">
          <Card>
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">Sample scenario (labelled)</Badge>
                  <Button
                    type="button"
                    size="sm"
                    disabled={solarLoading || !token}
                    onClick={() => void executeSolarPtes()}
                  >
                    {solarLoading ? 'Running…' : 'Run PTES Dispatch'}
                  </Button>
                </div>
              }
            >
              <CardTitle>Danish/Dutch Solar District + 25,000 m³ Stratified PTES</CardTitle>
              <CardDescription>
                ISO 9806 solar collector field coupled with multi-layer pit thermal energy storage, booster heat pump, and backup boiler (units: kW_th / kWh / EUR/kWh).
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="solar-area">Collector Area (m²)</FieldLabel>
                <Input
                  id="solar-area"
                  type="number"
                  value={solarAreaM2}
                  onChange={(e) => setSolarAreaM2(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="ptes-vol">PTES Volume (m³)</FieldLabel>
                <Input
                  id="ptes-vol"
                  type="number"
                  value={ptesVolumeM3}
                  onChange={(e) => setPtesVolumeM3(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="ptes-power">PTES Charge/Discharge Cap (kW_th)</FieldLabel>
                <Input
                  id="ptes-power"
                  type="number"
                  value={ptesMaxPowerKw}
                  onChange={(e) => setPtesMaxPowerKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="solar-hp">Booster Heat Pump (kW_th)</FieldLabel>
                <Input
                  id="solar-hp"
                  type="number"
                  value={solarHpKw}
                  onChange={(e) => setSolarHpKw(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {solarError ? (
            <Alert variant="danger">
              <AlertTitle>Solar PTES calculation error</AlertTitle>
              <AlertDescription>{solarError}</AlertDescription>
            </Alert>
          ) : null}

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Card loading={solarLoading && !solarResult}>
              <CardContent className="p-4">
                <CardStat
                  label="OPEX Savings vs Baseline"
                  value={formatNum(solarResult?.kpis.opex_savings_eur, 1)}
                  unit="EUR"
                  tone="success"
                  sublabel={`Opt: ${formatNum(solarResult?.kpis.optimized_opex_eur, 0)} EUR`}
                />
              </CardContent>
            </Card>
            <Card loading={solarLoading && !solarResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Solar Fraction"
                  value={formatNum(solarResult?.kpis.solar_fraction_pct, 1)}
                  unit="%"
                  tone="yellow"
                  sublabel={`PTES charged: ${formatNum((solarResult?.dispatch.total_ptes_charged_kwh ?? 0) / 1000, 2)} MWh`}
                />
              </CardContent>
            </Card>
            <Card loading={solarLoading && !solarResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Levelized Cost of Heat"
                  value={formatNum(solarResult?.kpis.lcoh_eur_per_mwh, 1)}
                  unit="EUR/MWh_th"
                  tone="brand"
                  sublabel={`Baseline: ${formatNum(solarResult?.kpis.baseline_lcoh_eur_per_mwh, 1)} EUR/MWh`}
                />
              </CardContent>
            </Card>
            <Card loading={solarLoading && !solarResult}>
              <CardContent className="p-4">
                <CardStat
                  label="CO₂ Reduction vs Gas"
                  value={formatNum(solarResult?.kpis.co2_reduction_pct, 1)}
                  unit="%"
                  tone="blue"
                  sublabel={`Bus residual: ${(solarResult?.kpis.max_bus_balance_error_kwh ?? 0).toExponential(1)} kWh`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card loading={solarLoading && !solarResult}>
              <CardHeader>
                <CardTitle>Thermal Supply Stack & PTES SoC</CardTitle>
                <CardDescription>Optimal dispatch across solar collector field, PTES, booster HP, and backup</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={solarDispatchChart} height={300} />
              </CardContent>
            </Card>
            <Card loading={solarLoading && !solarResult}>
              <CardHeader>
                <CardTitle>Stratified PTES Layer Temperatures</CardTitle>
                <CardDescription>Multi-layer water temperature profile from top (hot) to bottom (cold)</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={solarStratifiedChart} height={300} />
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* ── TAB 2: DEEP GEOTHERMAL ORC ────────────────────────────────────── */}
        <TabsContent value="geothermal-orc" className="space-y-4">
          <Card>
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">Sample scenario (labelled)</Badge>
                  <Button
                    type="button"
                    size="sm"
                    disabled={geoLoading || !token}
                    onClick={() => void executeGeothermalOrc()}
                  >
                    {geoLoading ? 'Running…' : 'Run Geothermal ORC'}
                  </Button>
                </div>
              }
            >
              <CardTitle>Deep Geothermal Doublet + Binary ORC + District TES</CardTitle>
              <CardDescription>
                Convex Slope Trick DP dispatch co-optimizing brine flow, binary ORC power generation, ESP parasitics, auxiliary boiler/HP, and TES (units: MW_th / MWh / EUR/MWh).
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel>Cogeneration Mode</FieldLabel>
                <Select value={geoMode} onValueChange={(v) => setGeoMode(v as 'parallel' | 'series')}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="parallel">Parallel (Split Brine)</SelectItem>
                    <SelectItem value="series">Series (Cascade ORC → DH)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>
              <Field>
                <FieldLabel htmlFor="geo-temp">Production Temp (°C)</FieldLabel>
                <Input
                  id="geo-temp"
                  type="number"
                  value={geoProdTempC}
                  onChange={(e) => setGeoProdTempC(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="geo-flow">Max Brine Flow (m³/h)</FieldLabel>
                <Input
                  id="geo-flow"
                  type="number"
                  value={geoFlowM3H}
                  onChange={(e) => setGeoFlowM3H(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="geo-tes">TES Capacity (MWh_th)</FieldLabel>
                <Input
                  id="geo-tes"
                  type="number"
                  value={geoTesMwh}
                  onChange={(e) => setGeoTesMwh(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {geoError ? (
            <Alert variant="danger">
              <AlertTitle>Geothermal ORC calculation error</AlertTitle>
              <AlertDescription>{geoError}</AlertDescription>
            </Alert>
          ) : null}

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Card loading={geoLoading && !geoResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Net Savings vs Heat-Only"
                  value={formatNum(geoResult?.kpis.net_savings_eur, 1)}
                  unit="EUR"
                  tone="success"
                  sublabel={`Reduction: ${formatNum(geoResult?.kpis.cost_reduction_pct, 1)}%`}
                />
              </CardContent>
            </Card>
            <Card loading={geoLoading && !geoResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Geothermal Heat Share"
                  value={formatNum(geoResult?.kpis.geothermal_heat_share_pct, 1)}
                  unit="%"
                  tone="brand"
                  sublabel={`Min reinjection: ${formatNum(geoResult?.kpis.min_reinjection_temp_c, 1)} °C`}
                />
              </CardContent>
            </Card>
            <Card loading={geoLoading && !geoResult}>
              <CardContent className="p-4">
                <CardStat
                  label="ORC Gross Power"
                  value={formatNum(geoResult?.kpis.orc_gross_electricity_mwh, 2)}
                  unit="MWh_e"
                  tone="violet"
                  sublabel={`ESP parasitic: ${formatNum(geoResult?.kpis.esp_parasitic_electricity_mwh, 2)} MWh_e`}
                />
              </CardContent>
            </Card>
            <Card loading={geoLoading && !geoResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Avoided Gas CO₂"
                  value={formatNum(geoResult?.kpis.avoided_natural_gas_co2_tco2e, 1)}
                  unit="tCO₂e"
                  tone="blue"
                  sublabel={`LCOH: ${formatNum(geoResult?.kpis.lcoh_eur_per_mwh_th, 1)} EUR/MWh`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card loading={geoLoading && !geoResult}>
              <CardHeader>
                <CardTitle>District Thermal Supply & TES State of Charge</CardTitle>
                <CardDescription>Geothermal direct heat, TES cycling, auxiliary HP, and backup boiler (MW_th)</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={geoThermalChart} height={300} />
              </CardContent>
            </Card>
            <Card loading={geoLoading && !geoResult}>
              <CardHeader>
                <CardTitle>Binary ORC Output, ESP Load & Reinjection Temp</CardTitle>
                <CardDescription>Electricity cogeneration balance against thermal reinjection safeguard</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={geoElectricChart} height={300} />
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* ── TAB 3: WtE / BIOMASS CHP ──────────────────────────────────────── */}
        <TabsContent value="wte-biomass-chp" className="space-y-4">
          <Card>
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">Sample scenario (labelled)</Badge>
                  <Button
                    type="button"
                    size="sm"
                    disabled={wteLoading || !token}
                    onClick={() => void executeWteChp()}
                  >
                    {wteLoading ? 'Running…' : 'Run WtE / Biomass CHP'}
                  </Button>
                </div>
              }
            >
              <CardTitle>Nordic WtE / Biomass Extraction-Condensing CHP + Flue-Gas Condensation</CardTitle>
              <CardDescription>
                Moisture-dependent LHV, flue-gas dew-point latent recovery, condensation heat pump, EU ETS fossil carbon pricing, and TES dispatch (units: MW_th / MWh / EUR/MWh).
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="wte-moisture">Fuel Moisture Fraction (0–0.65)</FieldLabel>
                <Input
                  id="wte-moisture"
                  type="number"
                  step="0.02"
                  value={wteMoisture}
                  onChange={(e) => setWteMoisture(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="wte-ets">EU ETS Price (EUR/tCO₂)</FieldLabel>
                <Input
                  id="wte-ets"
                  type="number"
                  value={wteEtsEur}
                  onChange={(e) => setWteEtsEur(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="wte-fuel-max">Max Fuel Thermal Input (MW_th)</FieldLabel>
                <Input
                  id="wte-fuel-max"
                  type="number"
                  value={wteFuelMaxMw}
                  onChange={(e) => setWteFuelMaxMw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="wte-tes">TES Capacity (MWh_th)</FieldLabel>
                <Input
                  id="wte-tes"
                  type="number"
                  value={wteTesMwh}
                  onChange={(e) => setWteTesMwh(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {wteError ? (
            <Alert variant="danger">
              <AlertTitle>WtE / Biomass CHP calculation error</AlertTitle>
              <AlertDescription>{wteError}</AlertDescription>
            </Alert>
          ) : null}

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Card loading={wteLoading && !wteResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Cost Savings vs Baseline"
                  value={formatNum(wteResult?.kpis.cost_savings_eur, 1)}
                  unit="EUR"
                  tone="success"
                  sublabel={`Net margin: ${formatNum(wteResult?.kpis.optimized_net_margin_eur, 0)} EUR`}
                />
              </CardContent>
            </Card>
            <Card loading={wteLoading && !wteResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Condensation Heat Recovered"
                  value={formatNum(wteResult?.kpis.recovered_total_condensation_heat_mwh, 1)}
                  unit="MWh_th"
                  tone="brand"
                  sublabel={`Fuel util. gain: +${formatNum(wteResult?.kpis.fuel_utilization_gain_pp, 1)} pp`}
                />
              </CardContent>
            </Card>
            <Card loading={wteLoading && !wteResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Fossil ETS CO₂ Saved"
                  value={formatNum(wteResult?.kpis.fossil_ets_co2_savings_tonnes, 2)}
                  unit="tCO₂"
                  tone="blue"
                  sublabel={`Aux boiler displaced: ${formatNum(wteResult?.kpis.aux_boiler_displaced_mwh, 1)} MWh`}
                />
              </CardContent>
            </Card>
            <Card loading={wteLoading && !wteResult}>
              <CardContent className="p-4">
                <CardStat
                  label="DP vs Economics Gap"
                  value={(wteResult?.solver_diagnostics.dp_vs_economics_gap_eur ?? 0).toExponential(1)}
                  unit="EUR"
                  tone="violet"
                  sublabel={`Mean HP COP: ${formatNum(wteResult?.kpis.mean_hp_cop, 2)}`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card loading={wteLoading && !wteResult}>
              <CardHeader>
                <CardTitle>CHP Thermal Supply & Flue-Gas Recovery</CardTitle>
                <CardDescription>Extraction heat, turbine bypass, direct condensation, condensation HP, aux boiler, and TES SoC</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={wteHeatChart} height={300} />
              </CardContent>
            </Card>
            <Card loading={wteLoading && !wteResult}>
              <CardHeader>
                <CardTitle>CHP Power Export & Condensation HP COP</CardTitle>
                <CardDescription>Power-to-heat modulation including negative electricity price periods</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={wteElectricChart} height={300} />
              </CardContent>
            </Card>
          </div>
        </TabsContent>

        {/* ── TAB 4: GREENHOUSE ENERGY HUB ──────────────────────────────────── */}
        <TabsContent value="greenhouse-hub" className="space-y-4">
          <Card>
            <CardHeader
              action={
                <div className="flex items-center gap-2">
                  <Badge variant="warning" size="sm">Sample scenario (labelled)</Badge>
                  <Button
                    type="button"
                    size="sm"
                    disabled={ghLoading || !token}
                    onClick={() => void executeGreenhouse()}
                  >
                    {ghLoading ? 'Running…' : 'Run Greenhouse Hub'}
                  </Button>
                </div>
              }
            >
              <CardTitle>Westland Horticultural Greenhouse CHP + HP + PAR LED + CO₂ Hub</CardTitle>
              <CardDescription>
                Co-optimizes daily light integral (DLI) price-shifted LED lighting, gas CHP spark-spread export, purified flue-gas CO₂ dosing, thermal buffer, and heat pump (units: kW / kWh / EUR/kWh, 1h step).
              </CardDescription>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Field>
                <FieldLabel htmlFor="gh-area">Greenhouse Area (m²)</FieldLabel>
                <Input
                  id="gh-area"
                  type="number"
                  value={ghAreaM2}
                  onChange={(e) => setGhAreaM2(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="gh-dli">DLI Target (mol/m²/day)</FieldLabel>
                <Input
                  id="gh-dli"
                  type="number"
                  value={ghDliTarget}
                  onChange={(e) => setGhDliTarget(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="gh-chp">CHP Electric Capacity (kW_e)</FieldLabel>
                <Input
                  id="gh-chp"
                  type="number"
                  value={ghChpKw}
                  onChange={(e) => setGhChpKw(e.target.value)}
                />
              </Field>
              <Field>
                <FieldLabel htmlFor="gh-buffer">Thermal Buffer (kWh_th)</FieldLabel>
                <Input
                  id="gh-buffer"
                  type="number"
                  value={ghBufferKwh}
                  onChange={(e) => setGhBufferKwh(e.target.value)}
                />
              </Field>
            </CardContent>
          </Card>

          {ghError ? (
            <Alert variant="danger">
              <AlertTitle>Greenhouse hub simulation error</AlertTitle>
              <AlertDescription>{ghError}</AlertDescription>
            </Alert>
          ) : null}

          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <Card loading={ghLoading && !ghResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Net Cost Savings"
                  value={formatNum(ghResult?.deltas.net_cost_savings_eur, 1)}
                  unit="EUR"
                  tone="success"
                  sublabel={`Savings: ${formatNum(ghResult?.deltas.net_cost_savings_pct, 1)}%`}
                />
              </CardContent>
            </Card>
            <Card loading={ghLoading && !ghResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Spark-Spread Export Revenue"
                  value={formatNum(ghResult?.deltas.spark_spread_export_revenue_eur, 1)}
                  unit="EUR"
                  tone="brand"
                  sublabel={`LED shift savings: ${formatNum(ghResult?.deltas.lighting_cost_savings_eur, 1)} EUR`}
                />
              </CardContent>
            </Card>
            <Card loading={ghLoading && !ghResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Pure Liquid CO₂ Avoided"
                  value={formatNum(ghResult?.deltas.pure_co2_avoided_kg, 0)}
                  unit="kg"
                  tone="blue"
                  sublabel={`Coverage: ${formatNum((ghResult?.flexible.kpis.co2_enrichment_coverage ?? 0) * 100, 1)}%`}
                />
              </CardContent>
            </Card>
            <Card loading={ghLoading && !ghResult}>
              <CardContent className="p-4">
                <CardStat
                  label="Conservation Check"
                  value={ghResult ? (ghResult.conservation.all_balanced ? 'Balanced' : 'Check') : '—'}
                  tone={ghResult?.conservation.all_balanced ? 'success' : 'warning'}
                  sublabel={`Horizon: ${ghResult?.horizon.n_days ?? 0} days (${ghResult?.horizon.n_steps ?? 0} steps)`}
                />
              </CardContent>
            </Card>
          </div>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card loading={ghLoading && !ghResult}>
              <CardHeader>
                <CardTitle>Greenhouse Heat Supply & Buffer SoC</CardTitle>
                <CardDescription>CHP thermal output, heat pump, backup boiler, and thermal buffer cycling</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={ghThermalChart} height={300} />
              </CardContent>
            </Card>
            <Card loading={ghLoading && !ghResult}>
              <CardHeader>
                <CardTitle>PAR LED Price-Shifting & CHP Grid Export</CardTitle>
                <CardDescription>Flexible LED lighting schedule compared with fixed photoperiod baseline</CardDescription>
              </CardHeader>
              <CardContent>
                <EChartsBase option={ghLightingChart} height={300} />
              </CardContent>
            </Card>
          </div>
        </TabsContent>
      </Tabs>
    </DashboardPageShell>
  )
}
