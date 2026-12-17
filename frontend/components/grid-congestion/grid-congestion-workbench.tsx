'use client'

import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSession } from 'next-auth/react'
import type { EChartsOption } from 'echarts'

import { EChartsBase } from '@/components/charts/echarts-base'
import { GRID_CONGESTION_DESCRIPTION } from '@/components/grid-congestion/grid-congestion-loading'
import { DashboardPageShell } from '@/components/layout'
import {
  Alert,
  AlertDescription,
  AlertTitle,
  Badge,
  BadgeGroup,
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
  Field,
  FieldLabel,
  Input,
  NetworkViewIcon,
  PageHeader,
  PeakBatteryIcon,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Spinner,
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
  TransformerWorkbenchIcon,
  WarningWorkbenchIcon,
} from '@/components/ui'
import { useChartTheme, withAlpha } from '@/hooks/use-chart-theme'
import {
  getEnvironments,
  runCablePoolingStudy,
  runFeederHostingStudy,
  runGopacsAtr85Study,
  type CablePoolingStudyRequest,
  type CablePoolingStudyResponse,
  type Environment,
  type FeederHostingStudyRequest,
  type FeederHostingStudyResponse,
  type GopacsAtr85StudyRequest,
  type GopacsAtr85StudyResponse,
} from '@/lib/api'

type WorkbenchTab = 'feeder' | 'gopacs' | 'cable-pooling'

// ---------------------------------------------------------------------------
// Labelled Sample Presets (always badged "Sample" in UI)
// ---------------------------------------------------------------------------
interface FeederPreset {
  id: string
  label: string
  description: string
  request: Omit<FeederHostingStudyRequest, 'environment_id'>
}

const FEEDER_PRESETS: readonly FeederPreset[] = [
  {
    id: 'nl-lv-radial',
    label: 'Dutch LV Radial Feeder (Sample)',
    description:
      '4-bus 0.4 kV radial LV feeder with strong midday PV export pushing end-of-line voltage near EN 50160 upper limit (+10%).',
    request: {
      feeder: {
        v_nom_kv: 0.4,
        v_slack_pu: 1.03,
        v_min_pu: 0.9,
        v_max_pu: 1.1,
        s_rated_kva: 400,
        buses: [
          { id: 'SUB', is_slack: true },
          { id: 'B1', p_load_kw: 14, q_load_kvar: 3.5 },
          { id: 'B2', p_load_kw: 12, q_load_kvar: 3.0 },
          { id: 'B3', p_load_kw: 10, q_load_kvar: 2.5 },
        ],
        branches: [
          {
            id: 'L1',
            from_bus: 'SUB',
            to_bus: 'B1',
            r_ohm_per_km: 0.206,
            x_ohm_per_km: 0.08,
            length_km: 0.22,
            i_max_a: 270,
          },
          {
            id: 'L2',
            from_bus: 'B1',
            to_bus: 'B2',
            r_ohm_per_km: 0.32,
            x_ohm_per_km: 0.082,
            length_km: 0.28,
            i_max_a: 210,
          },
          {
            id: 'L3',
            from_bus: 'B2',
            to_bus: 'B3',
            r_ohm_per_km: 0.32,
            x_ohm_per_km: 0.082,
            length_km: 0.3,
            i_max_a: 190,
          },
        ],
      },
      profiles: {
        bus_loads_kw: {
          B1: [16, 14, 12, 10, 10, 12, 18, 26, 30, 24, 18, 15],
          B2: [14, 12, 10, 8, 8, 10, 16, 22, 26, 20, 16, 13],
          B3: [12, 10, 8, 6, 6, 8, 14, 20, 24, 18, 14, 11],
        },
        bus_pv_kw: {
          B1: [0, 8, 24, 46, 62, 68, 56, 32, 12, 0, 0, 0],
          B2: [0, 10, 30, 56, 74, 80, 66, 38, 14, 0, 0, 0],
          B3: [0, 12, 36, 68, 88, 95, 78, 44, 16, 0, 0, 0],
        },
      },
      dt_hours: 2.0,
      volt_var_enabled: true,
      ev_power_factor: 0.98,
      include_timeseries: true,
    },
  },
  {
    id: 'rural-long-feeder',
    label: 'Long Rural PV Feeder (Sample)',
    description:
      'Higher-impedance rural LV branch where reactive Volt-Var droop directly recovers EN 50160 voltage compliance.',
    request: {
      feeder: {
        v_nom_kv: 0.4,
        v_slack_pu: 1.04,
        v_min_pu: 0.9,
        v_max_pu: 1.1,
        s_rated_kva: 250,
        buses: [
          { id: 'SUB', is_slack: true },
          { id: 'R1', p_load_kw: 8, q_load_kvar: 2.0 },
          { id: 'R2', p_load_kw: 6, q_load_kvar: 1.5 },
          { id: 'R3', p_load_kw: 5, q_load_kvar: 1.0 },
        ],
        branches: [
          {
            id: 'F1',
            from_bus: 'SUB',
            to_bus: 'R1',
            r_ohm_per_km: 0.32,
            x_ohm_per_km: 0.085,
            length_km: 0.3,
            i_max_a: 210,
          },
          {
            id: 'F2',
            from_bus: 'R1',
            to_bus: 'R2',
            r_ohm_per_km: 0.44,
            x_ohm_per_km: 0.09,
            length_km: 0.35,
            i_max_a: 165,
          },
          {
            id: 'F3',
            from_bus: 'R2',
            to_bus: 'R3',
            r_ohm_per_km: 0.44,
            x_ohm_per_km: 0.09,
            length_km: 0.35,
            i_max_a: 150,
          },
        ],
      },
      profiles: {
        bus_loads_kw: {
          R1: [10, 8, 6, 5, 6, 8, 12, 18, 22, 16, 12, 10],
          R2: [8, 6, 5, 4, 5, 7, 10, 15, 18, 14, 10, 8],
          R3: [6, 5, 4, 3, 4, 6, 9, 13, 16, 12, 8, 6],
        },
        bus_pv_kw: {
          R1: [0, 6, 20, 38, 48, 52, 42, 24, 8, 0, 0, 0],
          R2: [0, 8, 26, 46, 58, 62, 50, 28, 10, 0, 0, 0],
          R3: [0, 10, 30, 52, 65, 70, 56, 32, 12, 0, 0, 0],
        },
      },
      dt_hours: 2.0,
      volt_var_enabled: true,
      ev_power_factor: 0.96,
      include_timeseries: true,
    },
  },
]

interface GopacsPreset {
  id: string
  label: string
  description: string
  request: Omit<GopacsAtr85StudyRequest, 'environment_id'>
}

const GOPACS_PRESETS: readonly GopacsPreset[] = [
  {
    id: 'nl-congestion-day',
    label: 'NL Midday Over-Injection & ATR85 (Sample)',
    description:
      '4 intraday 15-min MTUs cleared via GOPACS IDCONS alongside two ATR85 non-firm solar/storage sites.',
    request: {
      congested_zone_id: 'NL-LV-EAST',
      mtu_hours: 0.25,
      max_spread_eur_per_mwh: 85,
      art13_compensation_eur_per_mwh: 145,
      timestep_hours: 1.0,
      non_firm_hour_budget_fraction: 0.15,
      include_timeseries: true,
      idcons_mtus: [
        {
          mtu_id: '11:45',
          congestion_direction: 'over_injection',
          required_relief_mw: 3.5,
          orders: [
            {
              order_id: 'IN-1145-A',
              zone_id: 'NL-LV-EAST',
              side: 'buy',
              volume_mw: 2.5,
              price_eur_per_mwh: 32,
            },
            {
              order_id: 'IN-1145-B',
              zone_id: 'NL-LV-EAST',
              side: 'buy',
              volume_mw: 1.5,
              price_eur_per_mwh: 24,
            },
            {
              order_id: 'OUT-1145-S',
              zone_id: 'NL-NORTH',
              side: 'sell',
              volume_mw: 5.0,
              price_eur_per_mwh: 52,
            },
          ],
        },
        {
          mtu_id: '12:00',
          congestion_direction: 'over_injection',
          required_relief_mw: 5.0,
          orders: [
            {
              order_id: 'IN-1200-A',
              zone_id: 'NL-LV-EAST',
              side: 'buy',
              volume_mw: 2.5,
              price_eur_per_mwh: 28,
            },
            {
              order_id: 'IN-1200-B',
              zone_id: 'NL-LV-EAST',
              side: 'buy',
              volume_mw: 1.5,
              price_eur_per_mwh: 18,
            },
            {
              order_id: 'OUT-1200-S1',
              zone_id: 'NL-WEST',
              side: 'sell',
              volume_mw: 3.0,
              price_eur_per_mwh: 56,
            },
            {
              order_id: 'OUT-1200-S2',
              zone_id: 'NL-NORTH',
              side: 'sell',
              volume_mw: 2.5,
              price_eur_per_mwh: 64,
            },
          ],
        },
        {
          mtu_id: '12:15',
          congestion_direction: 'over_injection',
          required_relief_mw: 4.5,
          orders: [
            {
              order_id: 'IN-1215-A',
              zone_id: 'NL-LV-EAST',
              side: 'buy',
              volume_mw: 3.0,
              price_eur_per_mwh: 26,
            },
            {
              order_id: 'OUT-1215-S',
              zone_id: 'NL-WEST',
              side: 'sell',
              volume_mw: 4.0,
              price_eur_per_mwh: 58,
            },
          ],
        },
        {
          mtu_id: '12:30',
          congestion_direction: 'over_injection',
          required_relief_mw: 3.0,
          orders: [
            {
              order_id: 'IN-1230-A',
              zone_id: 'NL-LV-EAST',
              side: 'buy',
              volume_mw: 3.0,
              price_eur_per_mwh: 30,
            },
            {
              order_id: 'OUT-1230-S',
              zone_id: 'NL-NORTH',
              side: 'sell',
              volume_mw: 3.5,
              price_eur_per_mwh: 54,
            },
          ],
        },
      ],
      flexible_connections: [
        {
          site_id: 'SOLAR-PARK-EAST',
          baseline_net_kw: [
            0, 0, 0, 0, 0, 0, -120, -340, -680, -920, -1080, -1150, -1100, -880,
            -520, -210, -40, 0, 0, 0, 0, 0, 0, 0,
          ],
          p_export_limit_kw: [
            1200, 1200, 1200, 1200, 1200, 1200, 1200, 1200, 1200, 1200, 650, 650,
            650, 1200, 1200, 1200, 1200, 1200, 1200, 1200, 1200, 1200, 1200, 1200,
          ],
          p_firm_export_kw: 600,
        },
        {
          site_id: 'COMMERCIAL-HUB-B',
          baseline_net_kw: [
            180, 160, 150, 150, 170, 210, 260, 320, 340, -180, -420, -560, -520,
            -310, 140, 280, 420, 560, 610, 580, 420, 310, 240, 200,
          ],
          p_import_limit_kw: [
            650, 650, 650, 650, 650, 650, 650, 650, 650, 650, 650, 650, 650, 650,
            650, 650, 650, 450, 450, 450, 650, 650, 650, 650,
          ],
          p_export_limit_kw: 600,
          p_firm_import_kw: 400,
          p_firm_export_kw: 350,
        },
      ],
    },
  },
  {
    id: 'atr85-budget-stress',
    label: 'ATR85 Hour-Budget Stress Test (Sample)',
    description:
      'Extended congestion window exceeding the 15% ATR85 non-firm hour budget, triggering Art. 13 involuntary compensation.',
    request: {
      congested_zone_id: 'NL-LV-SOUTH',
      mtu_hours: 0.25,
      max_spread_eur_per_mwh: 65,
      art13_compensation_eur_per_mwh: 150,
      timestep_hours: 1.0,
      non_firm_hour_budget_fraction: 0.15,
      include_timeseries: true,
      idcons_mtus: [
        {
          mtu_id: '13:00',
          congestion_direction: 'over_injection',
          required_relief_mw: 6.0,
          orders: [
            {
              order_id: 'IN-1300',
              zone_id: 'NL-LV-SOUTH',
              side: 'buy',
              volume_mw: 3.5,
              price_eur_per_mwh: 20,
            },
            {
              order_id: 'OUT-1300',
              zone_id: 'NL-WEST',
              side: 'sell',
              volume_mw: 4.0,
              price_eur_per_mwh: 62,
            },
          ],
        },
      ],
      flexible_connections: [
        {
          site_id: 'AGRI-PV-SOUTH',
          baseline_net_kw: [
            0, 0, 0, 0, 0, 0, -250, -520, -780, -960, -1020, -1040, -980, -860,
            -640, -340, -120, 0, 0, 0, 0, 0, 0, 0,
          ],
          p_export_limit_kw: [
            1100, 1100, 1100, 1100, 1100, 1100, 1100, 1100, 550, 550, 550, 550,
            550, 550, 1100, 1100, 1100, 1100, 1100, 1100, 1100, 1100, 1100, 1100,
          ],
          p_firm_export_kw: 500,
        },
      ],
    },
  },
]

interface CablePoolingPreset {
  id: string
  label: string
  description: string
  request: Omit<CablePoolingStudyRequest, 'environment_id'>
}

const CABLE_POOLING_PRESETS: readonly CablePoolingPreset[] = [
  {
    id: 'pv-wind-dc-bess',
    label: 'PV + Wind + DC-Coupled BESS (Sample)',
    description:
      '850 kWp PV + 450 kW Wind sharing a 500 kW grid export cap with negative midday prices and DC-coupled BESS clip recovery.',
    request: {
      pv_dc_kw: [
        0, 0, 0, 0, 0, 20, 95, 240, 440, 640, 790, 850, 830, 740, 590, 410, 210,
        70, 10, 0, 0, 0, 0, 0,
      ],
      wind_ac_kw: [
        340, 320, 310, 290, 270, 250, 220, 210, 190, 210, 240, 260, 250, 230, 240,
        280, 320, 360, 400, 420, 390, 360, 350, 330,
      ],
      pv_inverter_ac_max_kw: 680,
      grid_export_limit_kw: 500,
      export_price_eur_per_kwh: [
        0.07, 0.06, 0.055, 0.05, 0.055, 0.07, 0.09, 0.08, 0.05, 0.01, -0.03,
        -0.05, -0.04, -0.01, 0.03, 0.07, 0.11, 0.15, 0.18, 0.17, 0.14, 0.11,
        0.09, 0.08,
      ],
      step_hours: 1.0,
      bess_coupling: 'dc',
      bess_energy_kwh: 1500,
      bess_power_kw: 450,
      degradation_cost_eur_per_kwh: 0.02,
      grid_expansion_capex_eur_per_kw: 350,
      pv_installed_kwp: 850,
      wind_installed_kw: 450,
      allow_economic_curtailment: true,
      include_timeseries: true,
    },
  },
  {
    id: 'zero-export-hybrid',
    label: 'Tight Export Cap + AC-Coupled BESS (Sample)',
    description:
      'Constrained 320 kW shared export point with local industrial load and AC-coupled BESS shifting midday surplus to evening peak.',
    request: {
      pv_dc_kw: [
        0, 0, 0, 0, 0, 15, 80, 210, 390, 560, 690, 740, 720, 630, 490, 330, 160,
        45, 0, 0, 0, 0, 0, 0,
      ],
      wind_ac_kw: [
        210, 200, 190, 180, 175, 165, 150, 140, 145, 155, 170, 180, 175, 165, 170,
        195, 225, 250, 270, 280, 260, 240, 225, 215,
      ],
      site_load_kw: [
        90, 85, 80, 80, 85, 100, 140, 180, 210, 220, 215, 210, 205, 210, 200, 190,
        210, 240, 250, 220, 170, 140, 115, 100,
      ],
      pv_inverter_ac_max_kw: 620,
      grid_export_limit_kw: 320,
      export_price_eur_per_kwh: [
        0.08, 0.075, 0.07, 0.065, 0.07, 0.085, 0.1, 0.09, 0.04, 0.0, -0.04, -0.06,
        -0.03, 0.01, 0.05, 0.09, 0.13, 0.18, 0.21, 0.19, 0.15, 0.12, 0.095, 0.085,
      ],
      step_hours: 1.0,
      bess_coupling: 'ac',
      bess_energy_kwh: 1200,
      bess_power_kw: 350,
      degradation_cost_eur_per_kwh: 0.02,
      grid_expansion_capex_eur_per_kw: 400,
      pv_installed_kwp: 750,
      wind_installed_kw: 300,
      allow_economic_curtailment: true,
      include_timeseries: true,
    },
  },
]

function formatNum(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  return value.toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatEur(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—'
  const sign = value < 0 ? '-' : ''
  return `${sign}€${Math.abs(value).toLocaleString('en-US', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })}`
}

function formatSigned(value: number, digits = 1, suffix = ''): string {
  const prefix = value > 0 ? '+' : ''
  return `${prefix}${formatNum(value, digits)}${suffix}`
}

export function GridCongestionWorkbench() {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken
  const chartTheme = useChartTheme()

  const [activeTab, setActiveTab] = useState<WorkbenchTab>('feeder')

  // Environment selector state (real DB hydration)
  const [environments, setEnvironments] = useState<Environment[]>([])
  const [selectedEnvId, setSelectedEnvId] = useState<string>('none')
  const [envLoadError, setEnvLoadError] = useState<string | null>(null)

  const parsedEnvId = useMemo<number | null>(() => {
    if (selectedEnvId === 'none') return null
    const n = Number(selectedEnvId)
    return Number.isInteger(n) && n > 0 ? n : null
  }, [selectedEnvId])

  // Tab 1: Feeder Hosting & Volt-Var
  const [feederPresetId, setFeederPresetId] = useState<string>(FEEDER_PRESETS[0].id)
  const [voltVarEnabled, setVoltVarEnabled] = useState<boolean>(true)
  const [slackVoltagePu, setSlackVoltagePu] = useState<string>('1.03')
  const [evPowerFactor, setEvPowerFactor] = useState<string>('0.98')
  const [feederResult, setFeederResult] = useState<FeederHostingStudyResponse | null>(null)
  const [feederLoading, setFeederLoading] = useState<boolean>(false)
  const [feederError, setFeederError] = useState<string | null>(null)

  // Tab 2: GOPACS IDCONS & ATR85 DOE
  const [gopacsPresetId, setGopacsPresetId] = useState<string>(GOPACS_PRESETS[0].id)
  const [maxSpreadCap, setMaxSpreadCap] = useState<string>('85')
  const [art13Rate, setArt13Rate] = useState<string>('145')
  const [atr85BudgetPct, setAtr85BudgetPct] = useState<string>('15')
  const [gopacsResult, setGopacsResult] = useState<GopacsAtr85StudyResponse | null>(null)
  const [gopacsLoading, setGopacsLoading] = useState<boolean>(false)
  const [gopacsError, setGopacsError] = useState<string | null>(null)

  // Tab 3: Hybrid Cable Pooling
  const [cablePresetId, setCablePresetId] = useState<string>(CABLE_POOLING_PRESETS[0].id)
  const [bessCoupling, setBessCoupling] = useState<'dc' | 'ac'>('dc')
  const [exportLimitKw, setExportLimitKw] = useState<string>('500')
  const [bessEnergyKwh, setBessEnergyKwh] = useState<string>('1500')
  const [bessPowerKw, setBessPowerKw] = useState<string>('450')
  const [gridCapexPerKw, setGridCapexPerKw] = useState<string>('350')
  const [allowEconCurtail, setAllowEconCurtail] = useState<boolean>(true)
  const [useDbHydrationOverrides, setUseDbHydrationOverrides] = useState<boolean>(false)
  const [cableResult, setCableResult] = useState<CablePoolingStudyResponse | null>(null)
  const [cableLoading, setCableLoading] = useState<boolean>(false)
  const [cableError, setCableError] = useState<string | null>(null)

  // Load user's DB environments once authenticated (StrictMode-safe cleanup)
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

  // Preset sync helpers
  const handleFeederPresetChange = useCallback((id: string) => {
    setFeederPresetId(id)
    const preset = FEEDER_PRESETS.find((p) => p.id === id) ?? FEEDER_PRESETS[0]
    setVoltVarEnabled(preset.request.volt_var_enabled ?? true)
    setSlackVoltagePu(String(preset.request.feeder.v_slack_pu ?? 1.03))
    setEvPowerFactor(String(preset.request.ev_power_factor ?? 0.98))
    setFeederResult(null)
    setFeederError(null)
  }, [])

  const handleGopacsPresetChange = useCallback((id: string) => {
    setGopacsPresetId(id)
    const preset = GOPACS_PRESETS.find((p) => p.id === id) ?? GOPACS_PRESETS[0]
    setMaxSpreadCap(String(preset.request.max_spread_eur_per_mwh ?? 85))
    setArt13Rate(String(preset.request.art13_compensation_eur_per_mwh ?? 145))
    setAtr85BudgetPct(
      String(Math.round((preset.request.non_firm_hour_budget_fraction ?? 0.15) * 100)),
    )
    setGopacsResult(null)
    setGopacsError(null)
  }, [])

  const handleCablePresetChange = useCallback((id: string) => {
    setCablePresetId(id)
    const preset =
      CABLE_POOLING_PRESETS.find((p) => p.id === id) ?? CABLE_POOLING_PRESETS[0]
    setBessCoupling(preset.request.bess_coupling ?? 'dc')
    setExportLimitKw(String(preset.request.grid_export_limit_kw ?? 500))
    setBessEnergyKwh(String(preset.request.bess_energy_kwh ?? 1500))
    setBessPowerKw(String(preset.request.bess_power_kw ?? 450))
    setGridCapexPerKw(String(preset.request.grid_expansion_capex_eur_per_kw ?? 350))
    setAllowEconCurtail(preset.request.allow_economic_curtailment ?? true)
    setCableResult(null)
    setCableError(null)
  }, [])

  const handleEnvironmentChange = useCallback((value: string) => {
    setSelectedEnvId(value)
    setUseDbHydrationOverrides(value !== 'none')
    setFeederResult(null)
    setFeederError(null)
    setGopacsResult(null)
    setGopacsError(null)
    setCableResult(null)
    setCableError(null)
  }, [])

  // Request builders
  const buildFeederRequest = useCallback((): FeederHostingStudyRequest => {
    const preset =
      FEEDER_PRESETS.find((p) => p.id === feederPresetId) ?? FEEDER_PRESETS[0]
    const vSlack = Number(slackVoltagePu)
    const evPf = Number(evPowerFactor)
    const feederCopy = {
      ...preset.request.feeder,
      v_slack_pu: Number.isFinite(vSlack) && vSlack > 0 ? vSlack : 1.03,
    }
    if (parsedEnvId !== null && useDbHydrationOverrides) {
      delete feederCopy.s_rated_kva
    }
    return {
      ...preset.request,
      environment_id: parsedEnvId,
      feeder: feederCopy,
      volt_var_enabled: voltVarEnabled,
      ev_power_factor: Number.isFinite(evPf) && evPf > 0 && evPf <= 1 ? evPf : 0.98,
    }
  }, [
    evPowerFactor,
    feederPresetId,
    parsedEnvId,
    slackVoltagePu,
    useDbHydrationOverrides,
    voltVarEnabled,
  ])

  const buildGopacsRequest = useCallback((): GopacsAtr85StudyRequest => {
    const preset =
      GOPACS_PRESETS.find((p) => p.id === gopacsPresetId) ?? GOPACS_PRESETS[0]
    const spreadVal = Number(maxSpreadCap)
    const art13Val = Number(art13Rate)
    const budgetVal = Number(atr85BudgetPct)
    return {
      ...preset.request,
      environment_id: parsedEnvId,
      max_spread_eur_per_mwh:
        Number.isFinite(spreadVal) && spreadVal >= 0 ? spreadVal : 85,
      art13_compensation_eur_per_mwh:
        Number.isFinite(art13Val) && art13Val >= 0 ? art13Val : 145,
      non_firm_hour_budget_fraction:
        Number.isFinite(budgetVal) && budgetVal >= 0 && budgetVal <= 100
          ? budgetVal / 100
          : 0.15,
    }
  }, [art13Rate, atr85BudgetPct, gopacsPresetId, maxSpreadCap, parsedEnvId])

  const buildCableRequest = useCallback((): CablePoolingStudyRequest => {
    const preset =
      CABLE_POOLING_PRESETS.find((p) => p.id === cablePresetId) ??
      CABLE_POOLING_PRESETS[0]
    const expLim = Number(exportLimitKw)
    const bessE = Number(bessEnergyKwh)
    const bessP = Number(bessPowerKw)
    const capex = Number(gridCapexPerKw)
    const baseReq: CablePoolingStudyRequest = {
      ...preset.request,
      environment_id: parsedEnvId,
      bess_coupling: bessCoupling,
      grid_export_limit_kw: Number.isFinite(expLim) && expLim >= 0 ? expLim : 500,
      bess_energy_kwh: Number.isFinite(bessE) && bessE >= 0 ? bessE : 1500,
      bess_power_kw: Number.isFinite(bessP) && bessP >= 0 ? bessP : 450,
      grid_expansion_capex_eur_per_kw:
        Number.isFinite(capex) && capex >= 0 ? capex : 350,
      allow_economic_curtailment: allowEconCurtail,
    }
    if (parsedEnvId !== null && useDbHydrationOverrides) {
      delete baseReq.bess_energy_kwh
      delete baseReq.bess_power_kw
      delete baseReq.pv_installed_kwp
    }
    return baseReq
  }, [
    allowEconCurtail,
    bessCoupling,
    bessEnergyKwh,
    bessPowerKw,
    cablePresetId,
    exportLimitKw,
    gridCapexPerKw,
    parsedEnvId,
    useDbHydrationOverrides,
  ])

  // Explicit run handlers
  const handleRunFeeder = useCallback(async () => {
    if (!token) return
    setFeederLoading(true)
    setFeederError(null)
    try {
      const res = await runFeederHostingStudy(token, buildFeederRequest())
      setFeederResult(res)
    } catch (err: unknown) {
      setFeederError(
        err instanceof Error ? err.message : 'Feeder hosting study failed',
      )
    } finally {
      setFeederLoading(false)
    }
  }, [buildFeederRequest, token])

  const handleRunGopacs = useCallback(async () => {
    if (!token) return
    setGopacsLoading(true)
    setGopacsError(null)
    try {
      const res = await runGopacsAtr85Study(token, buildGopacsRequest())
      setGopacsResult(res)
    } catch (err: unknown) {
      setGopacsError(
        err instanceof Error ? err.message : 'GOPACS / ATR85 study failed',
      )
    } finally {
      setGopacsLoading(false)
    }
  }, [buildGopacsRequest, token])

  const handleRunCable = useCallback(async () => {
    if (!token) return
    setCableLoading(true)
    setCableError(null)
    try {
      const res = await runCablePoolingStudy(token, buildCableRequest())
      setCableResult(res)
    } catch (err: unknown) {
      setCableError(
        err instanceof Error ? err.message : 'Cable pooling study failed',
      )
    } finally {
      setCableLoading(false)
    }
  }, [buildCableRequest, token])

  // StrictMode-safe initial load per active tab:
  // Checks only committed React state (`*Result === null && *Error === null`),
  // never mutates a ref before the promise resolves, and avoids synchronous
  // setState in the effect body by deriving initial loading state.
  useEffect(() => {
    if (!token || activeTab !== 'feeder' || feederResult !== null || feederError !== null) return
    let cancelled = false
    runFeederHostingStudy(token, buildFeederRequest())
      .then((res) => {
        if (!cancelled) {
          setFeederResult(res)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setFeederError(
            err instanceof Error ? err.message : 'Feeder hosting study failed',
          )
        }
      })
    return () => {
      cancelled = true
    }
  }, [activeTab, buildFeederRequest, feederError, feederResult, token])

  useEffect(() => {
    if (!token || activeTab !== 'gopacs' || gopacsResult !== null || gopacsError !== null) return
    let cancelled = false
    runGopacsAtr85Study(token, buildGopacsRequest())
      .then((res) => {
        if (!cancelled) {
          setGopacsResult(res)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setGopacsError(
            err instanceof Error ? err.message : 'GOPACS / ATR85 study failed',
          )
        }
      })
    return () => {
      cancelled = true
    }
  }, [activeTab, buildGopacsRequest, gopacsError, gopacsResult, token])

  useEffect(() => {
    if (
      !token ||
      activeTab !== 'cable-pooling' ||
      cableResult !== null ||
      cableError !== null
    )
      return
    let cancelled = false
    runCablePoolingStudy(token, buildCableRequest())
      .then((res) => {
        if (!cancelled) {
          setCableResult(res)
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setCableError(
            err instanceof Error ? err.message : 'Cable pooling study failed',
          )
        }
      })
    return () => {
      cancelled = true
    }
  }, [activeTab, buildCableRequest, cableError, cableResult, token])

  const feederBusy =
    feederLoading ||
    (Boolean(token) && activeTab === 'feeder' && feederResult === null && feederError === null)
  const gopacsBusy =
    gopacsLoading ||
    (Boolean(token) && activeTab === 'gopacs' && gopacsResult === null && gopacsError === null)
  const cableBusy =
    cableLoading ||
    (Boolean(token) &&
      activeTab === 'cable-pooling' &&
      cableResult === null &&
      cableError === null)

  // -------------------------------------------------------------------------
  // ECharts Options (Token-driven palette via useChartTheme)
  // -------------------------------------------------------------------------
  const feederVoltageOption = useMemo<EChartsOption>(() => {
    if (!feederResult) return {}
    const busIds = Object.keys(feederResult.baseline_study.per_bus_summary)
    const baseVMax = busIds.map(
      (id) => feederResult.baseline_study.per_bus_summary[id]?.v_max_pu ?? null,
    )
    const activeVMax = busIds.map(
      (id) => feederResult.active_study.per_bus_summary[id]?.v_max_pu ?? null,
    )
    const activeVMin = busIds.map(
      (id) => feederResult.active_study.per_bus_summary[id]?.v_min_pu ?? null,
    )

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 24, bottom: 44 },
      xAxis: {
        type: 'category',
        data: busIds,
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'Voltage (p.u.)',
        min: Math.min(0.88, feederResult.v_min_pu - 0.02),
        max: Math.max(1.13, feederResult.v_max_pu + 0.03),
        axisLabel: {
          color: chartTheme.axisColor,
          formatter: (val: number) => val.toFixed(2),
        },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          id: 'base-vmax',
          name: 'Passive Unity-PF Vmax',
          type: 'line',
          data: baseVMax,
          symbolSize: 8,
          lineStyle: { color: chartTheme.danger, width: 2, type: 'dashed' },
          itemStyle: { color: chartTheme.danger },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: chartTheme.warning, type: 'dotted', width: 1.5 },
            data: [
              { yAxis: feederResult.v_max_pu, name: 'EN 50160 Max (+10%)' },
              { yAxis: feederResult.v_min_pu, name: 'EN 50160 Min (-10%)' },
            ],
          },
        },
        {
          id: 'active-vmax',
          name: 'Active Volt-Var Vmax',
          type: 'line',
          data: activeVMax,
          symbolSize: 8,
          lineStyle: { color: chartTheme.accent, width: 2.5 },
          itemStyle: { color: chartTheme.accent },
        },
        {
          id: 'active-vmin',
          name: 'Active Volt-Var Vmin',
          type: 'line',
          data: activeVMin,
          symbolSize: 7,
          lineStyle: { color: chartTheme.status.blue, width: 2 },
          itemStyle: { color: chartTheme.status.blue },
        },
      ],
    }
  }, [chartTheme, feederResult])

  const feederBranchOption = useMemo<EChartsOption>(() => {
    if (!feederResult) return {}
    const branches = feederResult.active_study.per_branch_summary
    const baseBranches = feederResult.baseline_study.per_branch_summary
    const labels = branches.map((b) => `${b.id} (${b.from_bus}→${b.to_bus})`)
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 24, bottom: 44 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'Loading (%)',
        axisLabel: { color: chartTheme.axisColor },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          id: 'branch-base',
          name: 'Passive Unity-PF (%)',
          type: 'bar',
          data: baseBranches.map((b) => Number((b.max_loading_pct ?? 0).toFixed(1))),
          itemStyle: {
            color: withAlpha(chartTheme.status.orange, 0.72),
            borderRadius: [4, 4, 0, 0],
          },
        },
        {
          id: 'branch-active',
          name: 'Active Volt-Var (%)',
          type: 'bar',
          data: branches.map((b) => Number((b.max_loading_pct ?? 0).toFixed(1))),
          itemStyle: {
            color: chartTheme.accent,
            borderRadius: [4, 4, 0, 0],
          },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: chartTheme.danger, type: 'dashed' },
            data: [{ yAxis: 100, name: 'Thermal Limit (100%)' }],
          },
        },
      ],
    }
  }, [chartTheme, feederResult])

  const gopacsReliefOption = useMemo<EChartsOption>(() => {
    if (!gopacsResult) return {}
    const categories = [
      ...gopacsResult.mtu_results.map((m) => `MTU ${m.mtu_id}`),
      ...gopacsResult.site_results.map((s) => s.site_id),
    ]
    const marketData = [
      ...gopacsResult.mtu_results.map((m) => Number(m.matched_energy_mwh.toFixed(3))),
      ...gopacsResult.site_results.map(() => 0),
    ]
    const voluntaryData = [
      ...gopacsResult.mtu_results.map(() => 0),
      ...gopacsResult.site_results.map((s) =>
        Number((s.voluntary_curtailed_kwh / 1000).toFixed(3)),
      ),
    ]
    const involuntaryData = [
      ...gopacsResult.mtu_results.map((m) => Number(m.art13_curtailment_mwh.toFixed(3))),
      ...gopacsResult.site_results.map((s) =>
        Number((s.involuntary_curtailed_kwh / 1000).toFixed(3)),
      ),
    ]

    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 52, right: 20, bottom: 48 },
      xAxis: {
        type: 'category',
        data: categories,
        axisLabel: { color: chartTheme.axisColor, rotate: categories.length > 5 ? 18 : 0 },
      },
      yAxis: {
        type: 'value',
        name: 'Relief (MWh)',
        axisLabel: { color: chartTheme.axisColor },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          id: 'market-relief',
          name: 'GOPACS IDCONS Market',
          type: 'bar',
          stack: 'relief',
          data: marketData,
          itemStyle: { color: chartTheme.accent },
        },
        {
          id: 'atr85-voluntary',
          name: 'ATR85 Voluntary Non-Firm',
          type: 'bar',
          stack: 'relief',
          data: voluntaryData,
          itemStyle: { color: chartTheme.status.blue },
        },
        {
          id: 'art13-mandatory',
          name: 'Art. 13 Mandatory Curtailment',
          type: 'bar',
          stack: 'relief',
          data: involuntaryData,
          itemStyle: { color: chartTheme.danger },
        },
      ],
    }
  }, [chartTheme, gopacsResult])

  const gopacsCostOption = useMemo<EChartsOption>(() => {
    if (!gopacsResult) return {}
    const d = gopacsResult.baseline_delta
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { top: 24, left: 64, right: 24, bottom: 36 },
      xAxis: {
        type: 'category',
        data: ['Art. 13-Only Baseline', 'GOPACS + ATR85 Portfolio', 'DSO Cost Saved'],
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'EUR',
        axisLabel: { color: chartTheme.axisColor },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          id: 'cost-comparison',
          type: 'bar',
          barMaxWidth: 56,
          data: [
            {
              value: Number(d.art13_only_baseline_cost_eur.toFixed(2)),
              itemStyle: { color: withAlpha(chartTheme.danger, 0.8), borderRadius: [4, 4, 0, 0] },
            },
            {
              value: Number(d.actual_total_dso_cost_eur.toFixed(2)),
              itemStyle: { color: chartTheme.status.blue, borderRadius: [4, 4, 0, 0] },
            },
            {
              value: Number(d.dso_cost_vs_art13_only_savings_eur.toFixed(2)),
              itemStyle: { color: chartTheme.accent, borderRadius: [4, 4, 0, 0] },
            },
          ],
        },
      ],
    }
  }, [chartTheme, gopacsResult])

  const cablePowerFlowOption = useMemo<EChartsOption>(() => {
    const ts = cableResult?.timeseries
    if (!ts) return {}
    const labels = ts.grid_export_kw.map((_, idx) => `H${String(idx).padStart(2, '0')}`)
    const combinedGen = ts.pv_dc_kw.map((pv, idx) =>
      Number((pv + (ts.wind_ac_kw[idx] ?? 0)).toFixed(1)),
    )
    const curtailedTotal = ts.curtailed_grid_kw.map((g, idx) =>
      Number(
        (
          g +
          (ts.curtailed_inverter_kw[idx] ?? 0) +
          (ts.curtailed_negative_price_kw[idx] ?? 0)
        ).toFixed(1),
      ),
    )
    const bessNet = ts.bess_ac_discharge_kw.map((dis, idx) => {
      const chg =
        (ts.bess_dc_charge_kw[idx] ?? 0) + (ts.bess_ac_charge_kw[idx] ?? 0)
      return Number((dis - chg).toFixed(1))
    })

    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 24, bottom: 48 },
      xAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: chartTheme.axisColor },
      },
      yAxis: {
        type: 'value',
        name: 'Power (kW)',
        axisLabel: { color: chartTheme.axisColor },
        splitLine: { lineStyle: { color: chartTheme.gridColor } },
      },
      series: [
        {
          id: 're-gen',
          name: 'PV + Wind Available',
          type: 'line',
          data: combinedGen,
          showSymbol: false,
          lineStyle: { color: chartTheme.node.pv, width: 2 },
          areaStyle: { color: withAlpha(chartTheme.node.pv, 0.14) },
        },
        {
          id: 'grid-export',
          name: 'Grid Export',
          type: 'line',
          data: ts.grid_export_kw.map((v) => Number(v.toFixed(1))),
          showSymbol: false,
          lineStyle: { color: chartTheme.accent, width: 2.5 },
        },
        {
          id: 'export-cap',
          name: 'Shared Export Cap',
          type: 'line',
          data: ts.grid_export_limit_kw.map((v) => Number(v.toFixed(1))),
          showSymbol: false,
          lineStyle: { color: chartTheme.danger, width: 1.8, type: 'dashed' },
        },
        {
          id: 'bess-net',
          name: 'BESS Net (+Dis / -Chg)',
          type: 'bar',
          data: bessNet,
          itemStyle: { color: withAlpha(chartTheme.node.bess, 0.72) },
        },
        {
          id: 'curtailed',
          name: 'Residual Curtailed',
          type: 'line',
          data: curtailedTotal,
          showSymbol: false,
          lineStyle: { color: chartTheme.status.orange, width: 1.5, type: 'dotted' },
        },
      ],
    }
  }, [cableResult, chartTheme])

  const cableWaterfallOption = useMemo<EChartsOption>(() => {
    if (!cableResult) return {}
    const e = cableResult.energy_summary
    const k = cableResult.cable_pooling_kpis
    return {
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      legend: { bottom: 0, textStyle: { color: chartTheme.axisColor } },
      grid: { top: 24, left: 56, right: 56, bottom: 48 },
      xAxis: {
        type: 'category',
        data: [
          'Standalone Baseline Curt.',
          'BESS Recovered',
          'Residual Curt.',
          'PV-Only Util.',
          'PV+Wind Util.',
          'Hybrid BESS Util.',
        ],
        axisLabel: { color: chartTheme.axisColor, rotate: 18 },
      },
      yAxis: [
        {
          type: 'value',
          name: 'Energy (MWh)',
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { lineStyle: { color: chartTheme.gridColor } },
        },
        {
          type: 'value',
          name: 'Utilization (%)',
          axisLabel: { color: chartTheme.axisColor },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          id: 'curt-mwh',
          name: 'Curtailment (MWh)',
          type: 'bar',
          yAxisIndex: 0,
          data: [
            {
              value: Number(e.baseline_total_curtailed_ac_equiv_mwh.toFixed(3)),
              itemStyle: { color: withAlpha(chartTheme.danger, 0.78), borderRadius: [4, 4, 0, 0] },
            },
            {
              value: Number(e.recovered_curtailment_mwh.toFixed(3)),
              itemStyle: { color: chartTheme.accent, borderRadius: [4, 4, 0, 0] },
            },
            {
              value: Number(e.total_curtailed_ac_equiv_mwh.toFixed(3)),
              itemStyle: { color: chartTheme.status.orange, borderRadius: [4, 4, 0, 0] },
            },
            null,
            null,
            null,
          ],
        },
        {
          id: 'conn-util',
          name: 'Grid Utilization (%)',
          type: 'bar',
          yAxisIndex: 1,
          data: [
            null,
            null,
            null,
            {
              value: Number(k.connection_utilization_pv_only_pct.toFixed(1)),
              itemStyle: { color: withAlpha(chartTheme.status.gray, 0.8), borderRadius: [4, 4, 0, 0] },
            },
            {
              value: Number(k.connection_utilization_pv_wind_pct.toFixed(1)),
              itemStyle: { color: chartTheme.status.blue, borderRadius: [4, 4, 0, 0] },
            },
            {
              value: Number(k.connection_utilization_hybrid_pct.toFixed(1)),
              itemStyle: { color: chartTheme.status.emerald, borderRadius: [4, 4, 0, 0] },
            },
          ],
        },
      ],
    }
  }, [cableResult, chartTheme])

  const activeEnvContext =
    activeTab === 'feeder'
      ? feederResult?.environment_context
      : activeTab === 'gopacs'
        ? gopacsResult?.environment_context
        : cableResult?.environment_context

  if (status === 'loading') {
    return (
      <DashboardPageShell
        header={
          <PageHeader
            back={{ href: '/dashboard', label: 'Dashboard' }}
            title="Grid congestion"
            description={GRID_CONGESTION_DESCRIPTION}
          />
        }
      >
        <div className="flex min-h-60 items-center justify-center gap-2 text-(--text-muted)">
          <Spinner size="sm" />
          <Text size="sm" tone="muted">
            Authenticating session...
          </Text>
        </div>
      </DashboardPageShell>
    )
  }

  return (
    <DashboardPageShell
      header={
        <PageHeader
          back={{ href: '/dashboard', label: 'Dashboard' }}
          title="Grid congestion"
          description={GRID_CONGESTION_DESCRIPTION}
          actions={
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="warning" size="sm">
                Sample presets labelled
              </Badge>
              {activeEnvContext?.data_source === 'environment_hydrated' && (
                <Badge variant="brand" size="sm" dot>
                  DB hydrated: {activeEnvContext.environment_name}
                </Badge>
              )}
            </div>
          }
        />
      }
    >
      {/* Environment Binding & Data Provenance Strip */}
      <Card rounded="xl">
        <CardHeader className="pb-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle>Site environment context</CardTitle>
              <CardDescription>
                Bind a saved environment to hydrate real LEC transformer, PV, and BESS
                capacities from PostgreSQL, or run standalone labelled sample scenarios.
              </CardDescription>
            </div>
            <BadgeGroup>
              <Badge variant="warning" size="sm">
                Sample
              </Badge>
              {parsedEnvId !== null ? (
                <Badge variant="success" size="sm" dot>
                  Environment #{parsedEnvId}
                </Badge>
              ) : (
                <Badge variant="neutral" size="sm">
                  Standalone sample mode
                </Badge>
              )}
            </BadgeGroup>
          </div>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            <Field>
              <FieldLabel htmlFor="grid-env-select">Database environment</FieldLabel>
              <Select value={selectedEnvId} onValueChange={handleEnvironmentChange}>
                <SelectTrigger id="grid-env-select" aria-label="Database environment">
                  <SelectValue placeholder="Standalone sample mode" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="none">Standalone (Sample presets only)</SelectItem>
                  {environments.map((env) => (
                    <SelectItem key={env.id} value={String(env.id)}>
                      {env.name} ({env.country})
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            <div className="flex items-end pb-1">
              <Switch
                id="db-hydrate-toggle"
                checked={useDbHydrationOverrides}
                disabled={parsedEnvId === null}
                onCheckedChange={(checked) => {
                  setUseDbHydrationOverrides(checked)
                  setFeederResult(null)
                  setCableResult(null)
                }}
                label="Hydrate omitted ratings from DB assets & LEC"
              />
            </div>
          </div>

          {envLoadError && (
            <Alert variant="warning">
              <AlertTitle>Environment list unavailable</AlertTitle>
              <AlertDescription>{envLoadError}</AlertDescription>
            </Alert>
          )}

          {activeEnvContext && activeEnvContext.hydration_notes.length > 0 && (
            <div className="rounded-lg border border-(--border-subtle) bg-(--surface-subtle) px-3.5 py-2.5 text-xs text-(--text-soft)">
              {activeEnvContext.hydration_notes.join(' · ')}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Main 3-Tab Congestion Workbench */}
      <Tabs
        value={activeTab}
        onValueChange={(next) => setActiveTab(next as WorkbenchTab)}
      >
        <TabsList>
          <TabsTrigger value="feeder">
            <NetworkViewIcon className="mr-1.5 size-4" aria-hidden="true" />
            Feeder Hosting & Volt-Var
          </TabsTrigger>
          <TabsTrigger value="gopacs">
            <TransformerWorkbenchIcon className="mr-1.5 size-4" aria-hidden="true" />
            GOPACS IDCONS & ATR85 DOE
          </TabsTrigger>
          <TabsTrigger value="cable-pooling">
            <PeakBatteryIcon className="mr-1.5 size-4" aria-hidden="true" />
            Hybrid Cable Pooling
          </TabsTrigger>
        </TabsList>

        {/* ================================================================ */}
        {/* TAB 1: FEEDER HOSTING & VOLT-VAR                                 */}
        {/* ================================================================ */}
        <TabsContent value="feeder" className="mt-4 flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Radial feeder screening parameters</CardTitle>
                  <CardDescription>
                    Compare passive unity-PF baseline against IEEE 1547 / EN 50549
                    Volt-Var reactive control and nodal PV/EV hosting capacity.
                  </CardDescription>
                </div>
                <Badge variant="warning" size="sm">
                  Sample topology
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field className="lg:col-span-2">
                <FieldLabel htmlFor="feeder-preset">Sample feeder scenario</FieldLabel>
                <Select value={feederPresetId} onValueChange={handleFeederPresetChange}>
                  <SelectTrigger id="feeder-preset">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FEEDER_PRESETS.map((preset) => (
                      <SelectItem key={preset.id} value={preset.id}>
                        {preset.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel htmlFor="slack-v-pu">Slack voltage (p.u.)</FieldLabel>
                <Input
                  id="slack-v-pu"
                  type="number"
                  step="0.01"
                  min="0.95"
                  max="1.08"
                  value={slackVoltagePu}
                  onChange={(e) => setSlackVoltagePu(e.target.value)}
                />
              </Field>

              <Field>
                <FieldLabel htmlFor="ev-pf">EV power factor</FieldLabel>
                <Input
                  id="ev-pf"
                  type="number"
                  step="0.01"
                  min="0.85"
                  max="1.0"
                  value={evPowerFactor}
                  onChange={(e) => setEvPowerFactor(e.target.value)}
                />
              </Field>

              <div className="flex flex-col justify-end gap-2">
                <Switch
                  id="volt-var-toggle"
                  checked={voltVarEnabled}
                  onCheckedChange={setVoltVarEnabled}
                  label="Enable Volt-Var"
                />
                <Button
                  type="button"
                  onClick={() => void handleRunFeeder()}
                  disabled={feederBusy || !token}
                >
                  {feederBusy ? <Spinner size="xs" /> : <BoltWorkbenchIcon className="size-4" />}
                  Run feeder study
                </Button>
              </div>
            </CardContent>
          </Card>

          {feederError && (
            <Alert variant="danger">
              <AlertTitle>Feeder study error</AlertTitle>
              <AlertDescription>{feederError}</AlertDescription>
            </Alert>
          )}

          {feederResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Bottleneck PV hosting uplift"
                    value={formatSigned(feederResult.baseline_delta.pv_hosting_uplift_kw, 1)}
                    unit="kW"
                    delta={Number(
                      feederResult.baseline_delta.pv_hosting_uplift_pct.toFixed(1),
                    )}
                    sublabel={`Unity PF ${formatNum(feederResult.baseline_delta.bottleneck_pv_unity_pf_kw, 1)} → VV ${formatNum(feederResult.baseline_delta.bottleneck_pv_volt_var_kw, 1)} kW`}
                    tone="brand"
                    icon={<SunWorkbenchIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Peak overvoltage reduction"
                    value={formatNum(feederResult.baseline_delta.v_max_reduction_pu, 4)}
                    unit="p.u."
                    sublabel={`Vmax ${formatNum(feederResult.baseline_study.v_max_pu, 4)} → ${formatNum(feederResult.active_study.v_max_pu, 4)} p.u.`}
                    tone="blue"
                    icon={<NetworkViewIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="EN 50160 voltage compliance"
                    value={formatNum(feederResult.active_study.en50160_compliance_pct, 1)}
                    unit="%"
                    trend={
                      feederResult.baseline_delta.en50160_compliance_delta_pct !== 0
                        ? `${formatSigned(feederResult.baseline_delta.en50160_compliance_delta_pct, 1)} pp`
                        : 'Matched baseline'
                    }
                    sublabel={`Baseline ${formatNum(feederResult.baseline_study.en50160_compliance_pct, 1)}%`}
                    tone={
                      feederResult.active_study.en50160_compliance_pct >= 95
                        ? 'success'
                        : 'warning'
                    }
                    icon={<CheckWorkbenchIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Peak branch & TX loading"
                    value={formatNum(feederResult.active_study.peak_branch_loading_pct, 1)}
                    unit="%"
                    sublabel={
                      feederResult.baseline_delta.energy_reconciled
                        ? `Energy reconciled · Loss ${formatNum(feederResult.active_study.loss_pct, 2)}%`
                        : 'Balance check failed'
                    }
                    tone={
                      (feederResult.active_study.peak_branch_loading_pct ?? 0) > 100
                        ? 'danger'
                        : 'success'
                    }
                    icon={<TransformerWorkbenchIcon />}
                  />
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Bus voltage profile vs EN 50160 bounds"
                  description="Passive unity-PF baseline compared against active Volt-Var droop (0.90–1.10 p.u.)."
                  height={320}
                  loading={feederBusy}
                >
                  <EChartsBase option={feederVoltageOption} height={320} />
                </ChartCard>

                <ChartCard
                  title="Branch peak thermal loading"
                  description="Maximum branch ampacity utilization across study horizon (% of I_max)."
                  height={320}
                  loading={feederBusy}
                >
                  <EChartsBase option={feederBranchOption} height={320} />
                </ChartCard>
              </div>

              <Card rounded="xl">
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>Nodal PV & EV hosting capacity</CardTitle>
                      <CardDescription>
                        Exact BFS bisection per non-slack bus showing unity-PF baseline vs
                        Volt-Var uplift and binding constraint.
                      </CardDescription>
                    </div>
                    <Badge
                      variant={
                        feederResult.baseline_delta.energy_reconciled
                          ? 'success'
                          : 'danger'
                      }
                      size="sm"
                      dot
                    >
                      {feederResult.baseline_delta.energy_reconciled
                        ? 'AC power balance reconciled'
                        : 'Balance mismatch'}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Bus</TableHead>
                        <TableHead className="text-right">Unity-PF PV (kW)</TableHead>
                        <TableHead className="text-right">Volt-Var PV (kW)</TableHead>
                        <TableHead className="text-right">Volt-Var Uplift</TableHead>
                        <TableHead>PV Binding Limit</TableHead>
                        <TableHead className="text-right">EV Hosting (kW)</TableHead>
                        <TableHead>EV Binding Limit</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {Object.values(feederResult.hosting_capacity.buses).map((bus) => (
                        <TableRow key={bus.bus_id}>
                          <TableCell className="font-medium">{bus.bus_id}</TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(bus.pv_hosting_capacity_unity_pf_kw, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums font-medium">
                            {formatNum(bus.pv_hosting_capacity_volt_var_kw, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            <Badge variant="success" size="sm">
                              {formatSigned(bus.volt_var_uplift_kw ?? 0, 1, ' kW')} (
                              {formatSigned(bus.volt_var_uplift_pct ?? 0, 1, '%')})
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <Badge variant="neutral" size="sm">
                              {bus.pv_binding_constraint}
                              {bus.pv_binding_element_id
                                ? ` · ${bus.pv_binding_element_id}`
                                : ''}
                            </Badge>
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(bus.ev_hosting_capacity_kw, 1)}
                          </TableCell>
                          <TableCell>
                            <Badge variant="neutral" size="sm">
                              {bus.ev_binding_constraint}
                              {bus.ev_binding_element_id
                                ? ` · ${bus.ev_binding_element_id}`
                                : ''}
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

        {/* ================================================================ */}
        {/* TAB 2: GOPACS IDCONS & ATR85 DOE                                 */}
        {/* ================================================================ */}
        <TabsContent value="gopacs" className="mt-4 flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>GOPACS IDCONS & ATR85 contract parameters</CardTitle>
                  <CardDescription>
                    Compare mandatory Art. 13 curtailment baseline against market-based
                    GOPACS IDCONS spreads and ATR85 85%/15% non-firm transport contracts.
                  </CardDescription>
                </div>
                <Badge variant="warning" size="sm">
                  Sample congestion day
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
              <Field className="lg:col-span-2">
                <FieldLabel htmlFor="gopacs-preset">Sample congestion scenario</FieldLabel>
                <Select value={gopacsPresetId} onValueChange={handleGopacsPresetChange}>
                  <SelectTrigger id="gopacs-preset">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {GOPACS_PRESETS.map((preset) => (
                      <SelectItem key={preset.id} value={preset.id}>
                        {preset.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel htmlFor="max-spread">Max GOPACS spread (€/MWh)</FieldLabel>
                <Input
                  id="max-spread"
                  type="number"
                  min="0"
                  step="5"
                  value={maxSpreadCap}
                  onChange={(e) => setMaxSpreadCap(e.target.value)}
                />
              </Field>

              <Field>
                <FieldLabel htmlFor="art13-rate">Art. 13 rate (€/MWh)</FieldLabel>
                <Input
                  id="art13-rate"
                  type="number"
                  min="0"
                  step="5"
                  value={art13Rate}
                  onChange={(e) => setArt13Rate(e.target.value)}
                />
              </Field>

              <div className="flex flex-col justify-end gap-2">
                <Field>
                  <FieldLabel htmlFor="atr85-budget">ATR85 non-firm budget (%)</FieldLabel>
                  <Input
                    id="atr85-budget"
                    type="number"
                    min="0"
                    max="100"
                    step="1"
                    value={atr85BudgetPct}
                    onChange={(e) => setAtr85BudgetPct(e.target.value)}
                  />
                </Field>
                <Button
                  type="button"
                  onClick={() => void handleRunGopacs()}
                  disabled={gopacsBusy || !token}
                >
                  {gopacsBusy ? (
                    <Spinner size="xs" />
                  ) : (
                    <TransformerWorkbenchIcon className="size-4" />
                  )}
                  Run GOPACS / ATR85
                </Button>
              </div>
            </CardContent>
          </Card>

          {gopacsError && (
            <Alert variant="danger">
              <AlertTitle>GOPACS / ATR85 study error</AlertTitle>
              <AlertDescription>{gopacsError}</AlertDescription>
            </Alert>
          )}

          {gopacsResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="DSO savings vs Art. 13-only"
                    value={formatEur(
                      gopacsResult.baseline_delta.dso_cost_vs_art13_only_savings_eur,
                      0,
                    )}
                    delta={Number(
                      gopacsResult.baseline_delta.dso_cost_savings_pct.toFixed(1),
                    )}
                    sublabel={`Baseline ${formatEur(gopacsResult.baseline_delta.art13_only_baseline_cost_eur, 0)} → Actual ${formatEur(gopacsResult.baseline_delta.actual_total_dso_cost_eur, 0)}`}
                    tone="brand"
                    icon={<CheckWorkbenchIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="GOPACS IDCONS market relief"
                    value={formatNum(gopacsResult.baseline_delta.market_relief_mwh, 2)}
                    unit="MWh"
                    trend={`${formatNum(gopacsResult.market_based_share * 100, 1)}% share`}
                    sublabel={`Avg spread €${formatNum(gopacsResult.weighted_avg_gopacs_spread_eur_per_mwh, 1)}/MWh`}
                    tone="success"
                    icon={<BoltWorkbenchIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="ATR85 contractual relief"
                    value={formatNum(
                      gopacsResult.baseline_delta.contractual_atr85_relief_mwh,
                      2,
                    )}
                    unit="MWh"
                    trend={`${formatNum(gopacsResult.contractual_flex_share * 100, 1)}% share`}
                    sublabel={
                      gopacsResult.all_sites_atr85_compliant
                        ? 'All sites within ATR85 budget'
                        : `${gopacsResult.non_compliant_site_ids.length} site(s) over budget`
                    }
                    tone={gopacsResult.all_sites_atr85_compliant ? 'blue' : 'warning'}
                    icon={<TransformerWorkbenchIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Residual Art. 13 curtailment"
                    value={formatNum(
                      gopacsResult.baseline_delta.art13_mandatory_relief_mwh,
                      2,
                    )}
                    unit="MWh"
                    sublabel={`Imbalance ${formatNum(gopacsResult.max_abs_system_imbalance_mw, 3)} MW · ${gopacsResult.all_reconciled ? 'Reconciled' : 'Check'}`}
                    tone={
                      gopacsResult.baseline_delta.art13_mandatory_relief_mwh > 0
                        ? 'danger'
                        : 'success'
                    }
                    icon={<WarningWorkbenchIcon />}
                  />
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Congestion relief breakdown by MTU & site"
                  description="Market-based GOPACS IDCONS vs ATR85 voluntary curtailment vs Art. 13 mandatory redispatch."
                  height={320}
                  loading={gopacsBusy}
                >
                  <EChartsBase option={gopacsReliefOption} height={320} />
                </ChartCard>

                <ChartCard
                  title="DSO cost vs Art. 13-only baseline"
                  description="Total DSO congestion spend compared against enforcing all relief as Art. 13 curtailment."
                  height={320}
                  loading={gopacsBusy}
                >
                  <EChartsBase option={gopacsCostOption} height={320} />
                </ChartCard>
              </div>

              <Card rounded="xl">
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>ATR85 / TDTR flexible connection compliance</CardTitle>
                      <CardDescription>
                        Voluntary non-firm curtailment within the 85%/15% hour budget vs
                        involuntary Art. 13 compensable curtailment.
                      </CardDescription>
                    </div>
                    <BadgeGroup>
                      <Badge
                        variant={gopacsResult.all_reconciled ? 'success' : 'danger'}
                        size="sm"
                        dot
                      >
                        {gopacsResult.all_reconciled
                          ? 'Zero national imbalance · Reconciled'
                          : 'Reconciliation warning'}
                      </Badge>
                    </BadgeGroup>
                  </div>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Site ID</TableHead>
                        <TableHead className="text-right">Voluntary (kWh)</TableHead>
                        <TableHead className="text-right">Involuntary Art. 13 (kWh)</TableHead>
                        <TableHead className="text-right">Curtailed / Budget (h)</TableHead>
                        <TableHead className="text-right">Art. 13 Comp.</TableHead>
                        <TableHead>ATR85 Compliance</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {gopacsResult.site_results.map((site) => (
                        <TableRow key={site.site_id}>
                          <TableCell className="font-medium">{site.site_id}</TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(site.voluntary_curtailed_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(site.involuntary_curtailed_kwh, 1)}
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatNum(site.curtailed_hours, 1)} /{' '}
                            {formatNum(site.atr85_budget_hours, 1)} h
                          </TableCell>
                          <TableCell className="text-right tabular-nums">
                            {formatEur(site.art13_compensation_eur, 2)}
                          </TableCell>
                          <TableCell>
                            <Badge
                              variant={site.atr85_budget_compliant ? 'success' : 'danger'}
                              size="sm"
                              dot
                            >
                              {site.atr85_budget_compliant
                                ? 'Within budget'
                                : `Exceeded (+${formatNum(site.atr85_budget_excess_hours, 1)} h)`}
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

        {/* ================================================================ */}
        {/* TAB 3: HYBRID CABLE POOLING                                      */}
        {/* ================================================================ */}
        <TabsContent value="cable-pooling" className="mt-4 flex flex-col gap-5">
          <Card rounded="xl">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>Hybrid PV + Wind + BESS cable pooling parameters</CardTitle>
                  <CardDescription>
                    Compare standalone renewable curtailment against DC/AC-coupled BESS
                    dispatch sharing a single congested grid export connection.
                  </CardDescription>
                </div>
                <Badge variant="warning" size="sm">
                  Sample generation & price curve
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6">
              <Field className="lg:col-span-2">
                <FieldLabel htmlFor="cable-preset">Sample hybrid scenario</FieldLabel>
                <Select value={cablePresetId} onValueChange={handleCablePresetChange}>
                  <SelectTrigger id="cable-preset">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {CABLE_POOLING_PRESETS.map((preset) => (
                      <SelectItem key={preset.id} value={preset.id}>
                        {preset.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel htmlFor="bess-coupling">BESS coupling</FieldLabel>
                <Select
                  value={bessCoupling}
                  onValueChange={(v) => setBessCoupling(v as 'dc' | 'ac')}
                >
                  <SelectTrigger id="bess-coupling">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="dc">DC-coupled (clipping recovery)</SelectItem>
                    <SelectItem value="ac">AC-coupled (shared bus)</SelectItem>
                  </SelectContent>
                </Select>
              </Field>

              <Field>
                <FieldLabel htmlFor="export-cap-kw">Export limit (kW)</FieldLabel>
                <Input
                  id="export-cap-kw"
                  type="number"
                  min="0"
                  step="25"
                  value={exportLimitKw}
                  onChange={(e) => setExportLimitKw(e.target.value)}
                />
              </Field>

              <Field>
                <FieldLabel htmlFor="bess-kwh">BESS energy (kWh)</FieldLabel>
                <Input
                  id="bess-kwh"
                  type="number"
                  min="0"
                  step="50"
                  value={bessEnergyKwh}
                  onChange={(e) => setBessEnergyKwh(e.target.value)}
                />
              </Field>

              <Field>
                <FieldLabel htmlFor="bess-kw">BESS power (kW)</FieldLabel>
                <Input
                  id="bess-kw"
                  type="number"
                  min="0"
                  step="25"
                  value={bessPowerKw}
                  onChange={(e) => setBessPowerKw(e.target.value)}
                />
              </Field>

              <Field className="lg:col-span-2">
                <FieldLabel htmlFor="grid-capex">
                  Deferred grid upgrade CAPEX (€/kW)
                </FieldLabel>
                <Input
                  id="grid-capex"
                  type="number"
                  min="0"
                  step="25"
                  value={gridCapexPerKw}
                  onChange={(e) => setGridCapexPerKw(e.target.value)}
                />
              </Field>

              <div className="flex items-end pb-1 lg:col-span-2">
                <Switch
                  id="econ-curtail-toggle"
                  checked={allowEconCurtail}
                  onCheckedChange={setAllowEconCurtail}
                  label="Curtail export during negative prices"
                />
              </div>

              <div className="flex items-end justify-end lg:col-span-2">
                <Button
                  type="button"
                  className="w-full sm:w-auto"
                  onClick={() => void handleRunCable()}
                  disabled={cableBusy || !token}
                >
                  {cableBusy ? (
                    <Spinner size="xs" />
                  ) : (
                    <PeakBatteryIcon className="size-4" />
                  )}
                  Run cable pooling study
                </Button>
              </div>
            </CardContent>
          </Card>

          {cableError && (
            <Alert variant="danger">
              <AlertTitle>Cable pooling study error</AlertTitle>
              <AlertDescription>{cableError}</AlertDescription>
            </Alert>
          )}

          {cableResult && (
            <>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Recovered curtailment"
                    value={formatNum(
                      cableResult.baseline_delta.recovered_curtailment_mwh,
                      2,
                    )}
                    unit="MWh"
                    delta={Number(
                      cableResult.baseline_delta.recovered_curtailment_pct.toFixed(1),
                    )}
                    sublabel={`Curt. rate ${formatNum(cableResult.energy_summary.baseline_curtailment_rate_pct, 1)}% → ${formatNum(cableResult.energy_summary.curtailment_rate_pct, 1)}%`}
                    tone="brand"
                    icon={<SunWorkbenchIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Net revenue uplift (BESS)"
                    value={formatEur(
                      cableResult.baseline_delta.net_revenue_delta_eur,
                      1,
                    )}
                    sublabel={`Baseline ${formatEur(cableResult.financial_summary.baseline_no_bess_net_revenue_eur, 0)} → Hybrid ${formatEur(cableResult.financial_summary.hybrid_net_revenue_eur, 0)}`}
                    tone="success"
                    icon={<PeakBatteryIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Deferred grid expansion CAPEX"
                    value={formatEur(
                      cableResult.baseline_delta.deferred_grid_capex_eur,
                      0,
                    )}
                    sublabel={`Avoided ${formatNum(cableResult.cable_pooling_kpis.avoided_grid_expansion_kw, 0)} kW (${formatNum(cableResult.cable_pooling_kpis.grid_connection_oversizing_ratio, 2)}x oversizing)`}
                    tone="violet"
                    icon={<TransformerWorkbenchIcon />}
                  />
                </Card>

                <Card rounded="xl" className="p-4">
                  <CardStat
                    label="Negative-price loss avoided"
                    value={formatEur(
                      cableResult.baseline_delta.negative_price_loss_avoided_eur,
                      1,
                    )}
                    sublabel={
                      cableResult.baseline_delta.all_conserved
                        ? `All DC/AC/SoC balances conserved (${cableResult.metadata.bess_coupling.toUpperCase()})`
                        : 'Conservation check failed'
                    }
                    tone="blue"
                    icon={<CheckWorkbenchIcon />}
                  />
                </Card>
              </div>

              <div className="grid gap-4 lg:grid-cols-2">
                <ChartCard
                  title="Hybrid cable pooling power-flow profile"
                  description="PV + Wind generation, shared export limit, BESS dispatch, and residual curtailment."
                  height={320}
                  loading={cableBusy}
                >
                  <EChartsBase option={cablePowerFlowOption} height={320} />
                </ChartCard>

                <ChartCard
                  title="Curtailment recovery & connection utilization"
                  description="Standalone curtailment recovery (MWh) and shared grid capacity factor uplift (%)."
                  height={320}
                  loading={cableBusy}
                >
                  <EChartsBase option={cableWaterfallOption} height={320} />
                </ChartCard>
              </div>

              <Card rounded="xl">
                <CardHeader>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle>Standalone vs hybrid cable pooling comparison</CardTitle>
                      <CardDescription>
                        Baseline-delta energy, financial, and grid utilization audit across
                        the shared export connection.
                      </CardDescription>
                    </div>
                    <Badge
                      variant={
                        cableResult.baseline_delta.all_conserved ? 'success' : 'danger'
                      }
                      size="sm"
                      dot
                    >
                      {cableResult.baseline_delta.all_conserved
                        ? 'DC/AC/SoC energy conserved'
                        : 'Conservation error'}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Metric</TableHead>
                        <TableHead className="text-right">Standalone / Baseline</TableHead>
                        <TableHead className="text-right">Hybrid Cable Pooling</TableHead>
                        <TableHead className="text-right">Delta</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      <TableRow>
                        <TableCell className="font-medium">Total curtailed energy</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatNum(
                            cableResult.energy_summary.baseline_total_curtailed_ac_equiv_mwh,
                            3,
                          )}{' '}
                          MWh
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatNum(
                            cableResult.energy_summary.total_curtailed_ac_equiv_mwh,
                            3,
                          )}{' '}
                          MWh
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          <Badge variant="success" size="sm">
                            -{formatNum(cableResult.baseline_delta.recovered_curtailment_mwh, 3)}{' '}
                            MWh
                          </Badge>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Curtailment rate</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatNum(
                            cableResult.energy_summary.baseline_curtailment_rate_pct,
                            2,
                          )}
                          %
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatNum(cableResult.energy_summary.curtailment_rate_pct, 2)}%
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatSigned(
                            cableResult.baseline_delta.curtailment_rate_delta_pct,
                            2,
                            ' pp',
                          )}
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">
                          Connection utilization (PV-only → Hybrid)
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatNum(
                            cableResult.cable_pooling_kpis
                              .connection_utilization_pv_only_pct,
                            1,
                          )}
                          %
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatNum(
                            cableResult.cable_pooling_kpis
                              .connection_utilization_hybrid_pct,
                            1,
                          )}
                          %
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          <Badge variant="brand" size="sm">
                            {formatSigned(
                              cableResult.cable_pooling_kpis
                                .connection_utilization_hybrid_pct -
                                cableResult.cable_pooling_kpis
                                  .connection_utilization_pv_only_pct,
                              1,
                              ' pp',
                            )}
                          </Badge>
                        </TableCell>
                      </TableRow>
                      <TableRow>
                        <TableCell className="font-medium">Net operating revenue</TableCell>
                        <TableCell className="text-right tabular-nums">
                          {formatEur(
                            cableResult.financial_summary
                              .baseline_no_bess_net_revenue_eur,
                            2,
                          )}
                        </TableCell>
                        <TableCell className="text-right tabular-nums font-medium">
                          {formatEur(
                            cableResult.financial_summary.hybrid_net_revenue_eur,
                            2,
                          )}
                        </TableCell>
                        <TableCell className="text-right tabular-nums">
                          <Badge variant="success" size="sm">
                            +{formatEur(cableResult.baseline_delta.net_revenue_delta_eur, 2)}
                          </Badge>
                        </TableCell>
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
