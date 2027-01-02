"use client";

import { Fragment, useEffect, useId, useMemo, useState } from "react";
import NextLink from "next/link";
import { useSession } from "next-auth/react";
import { useRouter, useSearchParams } from "next/navigation";
import { ChartCard } from '@/components/charts/chart-card'
import {
  EnergyTimeSeriesChart,
  type EnergyTimeSeriesReferenceLine,
  type EnergyTimeSeriesSeries,
} from '@/components/charts/energy-time-series-chart'
import { BarChart3, BatteryCharging, ChevronDown, Download, Gauge, Play } from '@/components/ui/solar-icons';

import {
  ApiError,
  apiFetch,
  apiFetchBlob,
  createEnvironmentRun,
  getEnvironment,
  getEnvironmentRun,
  listEnvironmentRuns,
  getScenarios,
  type BatteryFlows,
  type BatteryFlowSeries,
  type Environment,
  type EnvironmentRun,
  type EnvironmentRunKpis,
} from "@/lib/api";
import {
  extractStoredBuildingInfo,
  extractStoredRunConfig,
  extractStoredSimulationRows,
  extractStoredVisualizationRunState,
} from "@/lib/environment-metadata";
import {
  extractHourlyRun,
  hourlyLabels,
  type DataUsedItem,
  type HourlyRun,
} from "@/lib/simulation-hourly";
import { formatNumber } from '@/lib/formatters'
import { useBatteryFlows } from "@/hooks/use-battery-flows";
import { useEnvironmentRun } from "@/hooks/use-environment-run";
import type { SimulationRow } from "@/types/environment-metadata";
import { useHeaderState } from "@/components/layout/header-state";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardStat,
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
  EmptyState,
  Link,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
  Skeleton,
  SkeletonChart,
  Spinner,
  Text,
} from "@/components/ui";
import { cn } from "@/lib/utils";
import { getLatestCompletedRunForRow } from "@/lib/simulation-runs";
import { BATTERY_RESET_EXPLANATION } from "@/lib/visualization-utils";
import { EnergyTimeSeriesLink } from './energy-time-series-link'
import { YearOverview, yearScale, type YearQuantity, type YearScale } from './year-overview'
import { MIN_OVERVIEW_HOURS } from '@/lib/year-overview'

const TOOLBAR_SELECT_CLASS = 'w-auto min-w-32 gap-2 text-xs'

/**
 * Least height of a chart card in `--chart-min`: the battery flows add legend lines, which must not squeeze the plot.
 * `--data-used` is the room the "Data used" part of a community run takes on top of that.
 */
const CHART_MIN_CLASS =
  '[--chart-min:20rem] has-[[data-battery-flows]]:[--chart-min:28rem] max-sm:has-[[data-battery-flows]]:[--chart-min:48rem] [--data-used:0rem] has-[[data-data-used]]:[--data-used:6.5rem]'

interface SimKpis {
  self_consumption_rate?: number;
  self_sufficiency_rate?: number;
  peak_reduction_pct?: number;
  co2_reduction_kg?: number;
  battery_utilization?: number;
  annual_revenue_eur?: number;
}

interface FlatSim {
  id: number;
  scenario_name: string;
  status: string;
  kpis: SimKpis | null;
  pv_factor: number;
  bess_factor: number;
}

interface SimulationOption {
  id: string;
  label: string;
  isThermal: string;
  retrofitPackage: string;
  pvFactor: number;
  batteryCapacity: number;
  batteryScale: number;
  batteryRate: number;
  kpis: SimKpis | null;
}

interface ChartDatum {
  month: string;
  pvGeneration: number;
  baseLoad: number;
  powerExchange: number;
  batteryCharge: number;
  batteryDischarge: number;
  soc: number;
}

const MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

const DEFAULT_KPIS = {
  self_consumption_rate: 0.893,
  self_sufficiency_rate: 0.252,
  battery_utilization: 0.494,
  peak_reduction_pct: 50.6,
  annual_revenue_eur: 33327.8,
};

/** Page skeleton shared by the client and the route's `loading.tsx`. */
export function VisualizationLoadingSkeleton() {
  return (
    <div
      role="status"
      aria-label="Loading visualization"
      aria-busy="true"
      className="look-grid flex h-full min-h-0 flex-col gap-3 bg-(--surface-canvas) p-2.5"
    >
      <div className="flex shrink-0 items-center gap-2 rounded-xl border border-(--border-default) bg-(--surface-bg) px-3.5 py-2.5">
        <Skeleton className="h-4 w-28" />
        <Skeleton className="ml-2 h-7 w-40 rounded-md" />
        <Skeleton className="h-7 w-20 rounded-md" />
        <Skeleton className="h-7 w-40 rounded-md" />
        <Skeleton className="ml-auto h-7 w-24 rounded-md" />
        <Skeleton className="h-7 w-18 rounded-md" />
      </div>
      <div className="grid min-h-0 flex-1 grid-rows-2 gap-3">
        <SkeletonChart />
        <SkeletonChart />
      </div>
    </div>
  );
}

/** Synthetic KPIs derived from batteryScale when no real results exist. */
function syntheticKpis(batteryScale: number): SimKpis {
  const scale = Math.max(batteryScale, 0.1)
  return {
    self_consumption_rate: Math.min(0.65 + scale * 0.12, 0.99),
    self_sufficiency_rate: Math.min(0.13 + scale * 0.10, 0.99),
    battery_utilization: Math.min(scale * 0.52, 0.99),
    peak_reduction_pct: scale * 54,
    annual_revenue_eur: 27000 + scale * 7000,
  }
}

function buildSimulationOptions(
  rows: SimulationRow[],
  sims: FlatSim[],
): SimulationOption[] {
  if (rows.length > 0) {
    return rows.map((row, index) => {
      const sim = sims[index] ?? null;
      const batteryScale = Number(row.batteryScale || 0);
      return {
        id: row.id,
        label: row.description || `building-${row.id}`,
        isThermal: row.isThermal,
        retrofitPackage: row.retrofitPackage,
        pvFactor: Number(row.pvFactor || 0),
        batteryCapacity: Number(row.batteryCapacity || 0),
        batteryScale,
        batteryRate: Number(row.batteryRate || 0),
        // Use real KPIs when available, synthetic otherwise (avoids identical charts)
        kpis: sim?.kpis ?? syntheticKpis(batteryScale),
      };
    });
  }

  return sims.map((sim, index) => ({
    id: String(sim.id),
    label: sim.scenario_name || `building-${index + 1}`,
    isThermal: "0",
    retrofitPackage: "basic",
    pvFactor: sim.pv_factor,
    batteryCapacity: sim.bess_factor * 15,
    batteryScale: sim.bess_factor,
    batteryRate: sim.bess_factor * 7.5,
    kpis: sim.kpis ?? DEFAULT_KPIS,
  }));
}

function generateChartData(
  seed: number,
  pvScale: number,
  batteryScale: number,
): ChartDatum[] {
  const safePv = Math.max(pvScale, 0.25);
  const safeBattery = Math.max(batteryScale, 0.2);

  return MONTHS.map((month, index) => {
    const seasonal = Math.sin((index / 11) * Math.PI * 2 - 1.2);
    const stepPulse = (index % 3 === 1) ? 1.0 : (index % 3 === 2 ? 0.3 : -0.6);
    const altPulse = (index % 2 === 0) ? 0.9 : -0.8;

    const pvGeneration = Math.max(
      0,
      15 + seasonal * 65 + safePv * 45 + stepPulse * 20,
    );
    const baseLoad = Math.max(
      18,
      35 + (1 - seasonal) * 35 + altPulse * 28,
    );
    const powerExchange = (baseLoad - pvGeneration) * 0.85 + altPulse * 25 + seed * 8;
    const isCharging = (index >= 3 && index <= 7);
    const batteryCharge = isCharging
      ? Math.max(10, 35 + safeBattery * 40 + stepPulse * 25)
      : Math.max(0, 5 + stepPulse * 8);
    const isDischarging = (index >= 8 || index <= 2);
    const batteryDischarge = isDischarging
      ? -Math.max(15, 30 + safeBattery * 45 - stepPulse * 20)
      : -Math.max(0, 5 - altPulse * 8);
    const soc = Math.max(
      15,
      Math.min(98, 25 + (seasonal + 1) * 32 + safeBattery * 15 + stepPulse * 12),
    );

    return {
      month,
      pvGeneration: Number(pvGeneration.toFixed(1)),
      baseLoad: Number(baseLoad.toFixed(1)),
      powerExchange: Number(powerExchange.toFixed(1)),
      batteryCharge: Number(batteryCharge.toFixed(1)),
      batteryDischarge: Number(batteryDischarge.toFixed(1)),
      soc: Number(soc.toFixed(1)),
    };
  });
}

const FALLBACK_STEPS_PER_MONTH = 8

/** Deterministic pseudo-random value in [-1, 1) for a sample position. */
function fallbackJitter(seed: number, index: number): number {
  const x = Math.sin(index * 12.9898 + seed * 78.233) * 43758.5453
  return (x - Math.floor(x)) * 2 - 1
}

/**
 * Spreads the monthly preview over quarter-hour steps. Samples travel in runs of 2–4: inside a run
 * neighbours differ by only 0.1 (flat on screen, never equal); between runs the level visibly steps,
 * like dispatch that holds for a while and then moves.
 */
function expandMonthlySeries(
  data: ChartDatum[],
  select: (datum: ChartDatum) => number,
  bounds?: { min: number; max: number },
): number[] {
  const out: number[] = []
  data.forEach((datum, month) => {
    const level = select(datum)
    const amplitude = Math.max(Math.abs(level) * 0.08, 3)
    let step = 0
    let run = 0
    while (step < FALLBACK_STEPS_PER_MONTH) {
      const runLength = 2 + Math.floor((fallbackJitter(level, month * 31 + run) + 1) * 1.5)
      const offset = amplitude * fallbackJitter(level, month * 97 + run * 7 + 3)
      for (let k = 0; k < runLength && step < FALLBACK_STEPS_PER_MONTH; k++, step++) {
        const index = month * FALLBACK_STEPS_PER_MONTH + step
        const drift = run % 2 === 0 ? 0.1 * k : -0.1 * k
        let value = level + offset + drift
        // Reflect off the bounds instead of clamping so neighbours never collapse to the limit.
        if (bounds && value > bounds.max) value = 2 * bounds.max - value
        if (bounds && value < bounds.min) value = 2 * bounds.min - value
        value = +value.toFixed(1)
        if (index > 0 && value === out[index - 1]) {
          const up = +(value + 0.1).toFixed(1)
          value = bounds && up > bounds.max ? +(value - 0.1).toFixed(1) : up
        }
        out.push(value)
      }
      run++
    }
  })
  return out
}

function buildFallbackQuarterHourlyLabels(data: ChartDatum[]): string[] {
  return Array.from({ length: data.length * FALLBACK_STEPS_PER_MONTH }, (_, index) => {
    const minutes = index * 15
    return `${String(Math.floor(minutes / 60)).padStart(2, '0')}:${String(minutes % 60).padStart(2, '0')}`
  })
}

const BATTERY_FLOW_LINES: Array<{ id: keyof BatteryFlowSeries; label: string; color: string }> = [
  { id: 'pv_to_battery', label: 'PV → battery', color: 'var(--series-cat-2)' },
  { id: 'grid_to_battery', label: 'Grid → battery', color: 'var(--series-cat-4)' },
  { id: 'battery_to_demand', label: 'Battery → load', color: 'var(--series-battery)' },
  { id: 'battery_to_grid', label: 'Battery → grid', color: 'var(--series-cat-9)' },
]

/** Why a run's battery flows are not split. */
function describeUnsplitFlows({ reason, failed_hours: count }: BatteryFlows): string {
  const hours = `${formatNumber(count)} ${count === 1 ? 'hour' : 'hours'}`
  switch (reason) {
    case 'community':
      return 'A community run stores its batteries as one sum, so their flows cannot be split.'
    case 'power_balance':
      return `Power in and out does not add up in ${hours}. Either the contracted power cut the grid exchange, or an older calculation made this run.`
    case 'battery_energy':
      return `The battery level does not follow its charging and discharging in ${hours}. An older calculation made this run; run the experiment again to split it.`
    case 'both_directions':
      return `The battery charged and discharged at the same time in ${hours}, so its flows cannot be split.`
    default:
      return 'Hours or settings that the split needs are missing from this run or cannot be used.'
  }
}

function netSeries(plus: number[] | undefined, minus: number[] | undefined): number[] | undefined {
  return plus && minus ? plus.map((value, index) => +(value - (minus[index] ?? 0)).toFixed(3)) : undefined
}

/**
 * Hourly TROEF series; grid and battery are one net line each (+ import / + charging), SoC in % of the run's battery.
 * With `flows`, four lines by direction replace the net battery line. A line whose hours were not stored is left out.
 */
function buildHourlySeries({ series: s, config }: HourlyRun, flows: BatteryFlowSeries | null): EnergyTimeSeriesSeries[] {
  const socPercent =
    config.socUnit === 'kwh'
      ? s.soc?.map((kwh) => (config.batteryCapacityKwh > 0 ? +((kwh / config.batteryCapacityKwh) * 100).toFixed(1) : Number.NaN))
      : s.soc?.map((fraction) => +(fraction * 100).toFixed(1))
  const lines: Array<Omit<EnergyTimeSeriesSeries, 'values'> & { values?: number[] }> = [
    { id: 'pv', label: 'PV generation', unit: 'kW', axis: 'power', values: s.pv, color: 'var(--series-pv)', step: 'end' },
    { id: 'load', label: 'Base load', unit: 'kW', axis: 'power', values: s.demand, color: 'var(--series-load)', step: 'end' },
    {
      id: 'grid',
      label: 'Grid',
      unit: 'kW',
      axis: 'power',
      values: netSeries(s.grid_import, s.grid_export),
      color: 'var(--series-grid)',
      step: 'end',
    },
    ...(flows
      ? BATTERY_FLOW_LINES.map((line) => ({
          ...line,
          unit: 'kW',
          axis: 'power' as const,
          values: flows[line.id],
          step: 'end' as const,
          energyTotal: true,
        }))
      : [{
          id: 'battery',
          label: 'Battery',
          unit: 'kW',
          axis: 'power' as const,
          values: netSeries(s.battery_charge, s.battery_discharge),
          color: 'var(--series-battery)',
          step: 'end' as const,
        }]),
    { id: 'soc', label: 'SoC', unit: '%', axis: 'state', values: socPercent, color: 'var(--series-soc)', step: 'end' },
  ]
  return lines.filter((line): line is EnergyTimeSeriesSeries => line.values != null)
}

/** What the year cards can show of a run: the same values as its lines. Nothing for a run under a week. */
function buildYearQuantities({ series: s, config }: HourlyRun): YearQuantity[] {
  if (s.demand.length < MIN_OVERVIEW_HOURS) return []
  const quantities: YearQuantity[] = []
  const grid = netSeries(s.grid_import, s.grid_export)
  const battery = config.batteryCapacityKwh > 0 ? netSeries(s.battery_charge, s.battery_discharge) : undefined
  if (grid) quantities.push({ id: 'grid', label: 'Grid', values: grid, more: 'Import', less: 'Export' })
  quantities.push({ id: 'load', label: 'Base load', values: s.demand, more: 'Base load' })
  if (s.pv?.some((value) => value > 0)) quantities.push({ id: 'pv', label: 'PV', values: s.pv, more: 'PV' })
  if (battery) quantities.push({ id: 'battery', label: 'Battery', values: battery, more: 'Charge', less: 'Discharge' })
  return quantities
}

const scaleOfRuns = (runs: Array<HourlyRun | null>) =>
  yearScale(runs.map((run) => (run ? buildYearQuantities(run) : [])))

/** The year cards of a run; nothing when it is too short for them. */
function RunYear({ hourly, scale, name, chartId }: { hourly: HourlyRun; scale: YearScale; name?: string; chartId: string }) {
  const quantities = useMemo(() => buildYearQuantities(hourly), [hourly])
  const startDate = useMemo(() => new Date(hourly.config.year, 0, 1), [hourly.config.year])
  if (quantities.length === 0) return null
  return (
    <YearOverview quantities={quantities} scale={scale} startDate={startDate} gridLimitKw={hourly.config.gridLimitKw} name={name} chartId={chartId} />
  )
}

/** SoC band of the run on the state axis; none without a SoC line to read it against. */
function buildSocReferenceLines({ series, config }: HourlyRun): EnergyTimeSeriesReferenceLine[] {
  const lines: EnergyTimeSeriesReferenceLine[] = []
  if (!series.soc) return lines
  if (config.socMinPct != null) lines.push({ axis: 'state', value: config.socMinPct, label: `SoC min ${formatNumber(config.socMinPct, 0)}%` })
  if (config.socMaxPct != null) lines.push({ axis: 'state', value: config.socMaxPct, label: `SoC max ${formatNumber(config.socMaxPct, 0)}%` })
  return lines
}

/** Monthly preview spread over quarter-hour steps; same series ids as the hourly run. */
function buildFallbackSeries(data: ChartDatum[]): EnergyTimeSeriesSeries[] {
  return [
    { id: 'pv', label: 'PV generation', unit: 'kW', axis: 'power', values: expandMonthlySeries(data, (d) => d.pvGeneration, { min: 0, max: Infinity }), color: 'var(--series-pv)', step: 'end' },
    { id: 'load', label: 'Base load', unit: 'kW', axis: 'power', values: expandMonthlySeries(data, (d) => d.baseLoad), color: 'var(--series-load)', step: 'end' },
    { id: 'grid', label: 'Grid', unit: 'kW', axis: 'power', values: expandMonthlySeries(data, (d) => d.powerExchange), color: 'var(--series-grid)', step: 'end' },
    // The monthly discharge figure is already negative, so charge + discharge is the net battery line.
    { id: 'battery', label: 'Battery', unit: 'kW', axis: 'power', values: expandMonthlySeries(data, (d) => d.batteryCharge + d.batteryDischarge), color: 'var(--series-battery)', step: 'end' },
    { id: 'soc', label: 'SoC', unit: '%', axis: 'state', values: expandMonthlySeries(data, (d) => d.soc, { min: 0, max: 100 }), color: 'var(--series-soc)', step: 'end' },
  ]
}

interface RunKpiStat {
  key: string
  label: string
  value: string
  unit: string
}

/** Selected KPIs of one simulation: stored run results first, simulation or synthetic values otherwise. */
function buildRunKpiStats(selectedKpis: string[], kpis: SimKpis | null, realKpis: EnvironmentRunKpis | null): RunKpiStat[] {
  const stats: RunKpiStat[] = []
  if (selectedKpis.includes('SC')) {
    stats.push({
      key: 'SC',
      label: 'Self-consumption',
      unit: '%',
      value: formatNumber(realKpis ? realKpis.SC * 100 : (kpis?.self_consumption_rate ?? DEFAULT_KPIS.self_consumption_rate) * 100, 1),
    })
  }
  if (selectedKpis.includes('SS')) {
    stats.push({
      key: 'SS',
      label: 'Self-sufficiency',
      unit: '%',
      value: formatNumber(realKpis ? realKpis.SS * 100 : (kpis?.self_sufficiency_rate ?? DEFAULT_KPIS.self_sufficiency_rate) * 100, 1),
    })
  }
  if (selectedKpis.includes('BESS')) {
    stats.push({
      key: 'BESS',
      label: 'Battery use',
      unit: '%',
      value: formatNumber(realKpis ? realKpis.BESS * 100 : (kpis?.battery_utilization ?? DEFAULT_KPIS.battery_utilization) * 100, 1),
    })
  }
  if (selectedKpis.includes('FP')) {
    stats.push({
      key: 'FP',
      label: 'Peak reduction',
      unit: '%',
      value: formatNumber(realKpis ? realKpis.FP * 100 : (kpis?.peak_reduction_pct ?? DEFAULT_KPIS.peak_reduction_pct), 1),
    })
  }
  if (selectedKpis.includes('Cap')) {
    stats.push({ key: 'Cap', label: 'Battery capacity', unit: 'kWh', value: formatNumber(realKpis ? realKpis.Cap : 15, 0) })
  }
  if (selectedKpis.includes('Cost')) {
    stats.push({
      key: 'Cost',
      label: 'Annual revenue',
      unit: '€',
      value: formatNumber(realKpis ? realKpis.Cost : (kpis?.annual_revenue_eur ?? DEFAULT_KPIS.annual_revenue_eur), 0),
    })
  }
  return stats
}

interface ComparisonDeltaItem {
  key: 'SC' | 'SS' | 'FP' | 'Cost'
  label: string
  formatted: string
  tone: 'success' | 'danger' | 'neutral'
}

function resolveComparisonKpis(kpis: SimKpis | null, realKpis: EnvironmentRunKpis | null) {
  return {
    SC: realKpis ? realKpis.SC * 100 : (kpis?.self_consumption_rate ?? DEFAULT_KPIS.self_consumption_rate) * 100,
    SS: realKpis ? realKpis.SS * 100 : (kpis?.self_sufficiency_rate ?? DEFAULT_KPIS.self_sufficiency_rate) * 100,
    FP: realKpis ? realKpis.FP * 100 : (kpis?.peak_reduction_pct ?? DEFAULT_KPIS.peak_reduction_pct),
    Cost: realKpis ? realKpis.Cost : (kpis?.annual_revenue_eur ?? DEFAULT_KPIS.annual_revenue_eur),
  }
}

function formatKpiDelta(diff: number, kind: 'pp' | 'eur'): { formatted: string; tone: 'success' | 'danger' | 'neutral' } {
  if (!Number.isFinite(diff)) {
    return { formatted: '—', tone: 'neutral' }
  }
  if (kind === 'pp') {
    const rounded = Number(diff.toFixed(1))
    if (rounded === 0) return { formatted: '0.0 pp', tone: 'neutral' }
    const sign = rounded > 0 ? '+' : '−'
    return {
      formatted: `${sign}${formatNumber(Math.abs(rounded), 1)} pp`,
      tone: rounded > 0 ? 'success' : 'danger',
    }
  }
  const rounded = Math.round(diff)
  if (rounded === 0) return { formatted: '€0', tone: 'neutral' }
  const sign = rounded > 0 ? '+' : '−'
  return {
    formatted: `${sign}€${formatNumber(Math.abs(rounded), 0)}`,
    tone: rounded > 0 ? 'success' : 'danger',
  }
}

function buildComparisonDeltas(
  primaryKpis: SimKpis | null,
  primaryRealKpis: EnvironmentRunKpis | null,
  secondaryKpis: SimKpis | null,
  secondaryRealKpis: EnvironmentRunKpis | null,
): ComparisonDeltaItem[] {
  const primary = resolveComparisonKpis(primaryKpis, primaryRealKpis)
  const secondary = resolveComparisonKpis(secondaryKpis, secondaryRealKpis)
  return [
    { key: 'SC', label: 'Self-consumption', ...formatKpiDelta(secondary.SC - primary.SC, 'pp') },
    { key: 'SS', label: 'Self-sufficiency', ...formatKpiDelta(secondary.SS - primary.SS, 'pp') },
    { key: 'FP', label: 'Peak reduction', ...formatKpiDelta(secondary.FP - primary.FP, 'pp') },
    { key: 'Cost', label: 'Annual revenue', ...formatKpiDelta(secondary.Cost - primary.Cost, 'eur') },
  ]
}

function ComparisonDeltaStrip({
  primaryLabel,
  secondaryLabel,
  primaryKpis,
  primaryRealKpis,
  secondaryKpis,
  secondaryRealKpis,
}: {
  primaryLabel: string
  secondaryLabel: string
  primaryKpis: SimKpis | null
  primaryRealKpis: EnvironmentRunKpis | null
  secondaryKpis: SimKpis | null
  secondaryRealKpis: EnvironmentRunKpis | null
}) {
  const deltas = useMemo(
    () => buildComparisonDeltas(primaryKpis, primaryRealKpis, secondaryKpis, secondaryRealKpis),
    [primaryKpis, primaryRealKpis, secondaryKpis, secondaryRealKpis],
  )
  const isSampleEstimate = primaryRealKpis == null || secondaryRealKpis == null

  return (
    <Card
      as="section"
      rounded="xl"
      aria-label="Scenario comparison delta"
      data-testid="comparison-delta-strip"
      className="shrink-0 border-(--border-default) bg-(--surface-bg) px-3.5 py-2.5 shadow-none"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-(--border-subtle) pb-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Text as="span" size="xs" weight="semibold">
            {secondaryLabel}
          </Text>
          <Text as="span" size="xs" tone="muted">
            vs {primaryLabel}
          </Text>
          <Badge variant="neutral" size="xs">
            Baseline: {primaryLabel}
          </Badge>
        </div>
        <Badge variant={isSampleEstimate ? 'warning' : 'success'} size="sm">
          {isSampleEstimate ? 'Sample estimate' : 'Stored runs'}
        </Badge>
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {deltas.map((item) => (
          <div key={item.key} className="flex flex-col gap-0.5" data-testid={`delta-${item.key}`}>
            <Text as="dt" size="xs" tone="muted">
              {item.label}
            </Text>
            <Text
              as="dd"
              size="sm"
              weight="semibold"
              mono
              tone={item.tone === 'neutral' ? 'muted' : item.tone}
              data-tone={item.tone}
            >
              {item.formatted}
            </Text>
          </div>
        ))}
      </dl>
    </Card>
  )
}

/** What a community run was calculated with, so that sample or estimated data is never taken for the user's own. */
function DataUsed({ items }: { items: DataUsedItem[] }) {
  return (
    <section aria-label="Data used" data-data-used="" className="max-h-24 shrink-0 overflow-y-auto border-t border-(--border-subtle) px-3 pt-2 text-xs">
      <Text as="h4" size="xs" weight="semibold">Data used</Text>
      <dl className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
        {items.map((item) => (
          <div key={item.label} className="flex min-w-0 gap-1.5">
            <dt className="shrink-0 text-(--text-muted)">{item.label}</dt>
            <dd className={cn('min-w-0 tabular-nums text-pretty wrap-anywhere', item.caution ? 'text-(--warning-foreground)' : 'text-(--text-default)')}>
              {item.value}
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

function VisualizationChartCard({
  id,
  data,
  hourly,
  kpis,
  realKpis,
  selectedKpis,
  label,
  showSampleBadge = true,
}: {
  id?: string;
  /** Monthly estimates are only available in the unpinned preview. */
  data: ChartDatum[] | null;
  hourly: HourlyRun | null;
  kpis: SimKpis | null;
  realKpis: EnvironmentRunKpis | null;
  selectedKpis: string[];
  label: string;
  /** False when a chart above already carries the "Sample data" badge. */
  showSampleBadge?: boolean;
}) {
  const isSampleSeries = hourly == null && data != null
  const sampleInputs = hourly?.sampleInputs ?? null
  const hasSampleDataBadge = sampleInputs != null && showSampleBadge
  const inputNotes = [
    sampleInputs ? ` · sample ${sampleInputs}` : '',
    hourly?.withoutPvFile ? ' · no PV file, counted as 0' : '',
    hourly?.batteryResetDaily ? ' · battery reset every day' : '',
  ].join('')
  const isSampleKpis = realKpis == null
  const stats = realKpis || data ? buildRunKpiStats(selectedKpis, kpis, realKpis) : []
  const year = hourly?.config.year
  const sampleCount = hourly?.series.demand.length ?? 0
  const labels = useMemo(
    () => (year != null ? hourlyLabels(year, sampleCount) : data ? buildFallbackQuarterHourlyLabels(data) : []),
    [year, sampleCount, data],
  )
  const startDate = useMemo(() => (year != null ? new Date(year, 0, 1) : undefined), [year])
  const canSplitBattery = hourly != null && hourly.config.batteryCapacityKwh > 0
  const [flowsOn, setFlowsOn] = useState(false)
  const batteryFlows = useBatteryFlows(hourly?.source ?? null, flowsOn)
  const flows = batteryFlows.data?.flows ?? null
  const series = useMemo(
    () => (hourly ? buildHourlySeries(hourly, flows) : data ? buildFallbackSeries(data) : []),
    [hourly, flows, data],
  )
  const referenceLines = useMemo(() => (hourly ? buildSocReferenceLines(hourly) : undefined), [hourly])

  return (
    <ChartCard
      id={id}
      title={label}
      description={
        hourly
          ? `Hourly dispatch · ${year} · ${formatNumber(hourly.config.batteryCapacityKwh, 0)} kWh battery${inputNotes}`
          : data ? 'Monthly preview — run Plot for hourly results' : 'No hourly dispatch was stored'
      }
      height="fill"
      actions={
        isSampleSeries || hasSampleDataBadge || canSplitBattery || stats.length > 0 ? (
          <div className="flex items-center gap-2">
            {isSampleSeries && (
              <Badge variant="warning" size="sm">
                Sample preview
              </Badge>
            )}
            {hasSampleDataBadge && (
              <Badge variant="warning" size="sm">
                Sample data
              </Badge>
            )}
            {canSplitBattery && (
              <Button
                variant={flowsOn ? 'secondary' : 'outline'}
                size="sm"
                aria-pressed={flowsOn}
                aria-label={`Battery flows for ${label}`}
                // The outline variant has a border: keep its room, so that switching moves nothing.
                className={cn(flowsOn && 'border border-transparent')}
                loading={batteryFlows.loading}
                onClick={() => setFlowsOn((on) => !on)}
              >
                {!batteryFlows.loading && <BatteryCharging aria-hidden="true" />}
                Battery flows
              </Button>
            )}
            {stats.length > 0 && (
              <Sheet>
                <SheetTrigger asChild>
                  <Button variant="outline" size="sm" aria-label={`Run KPIs for ${label}`}>
                    <Gauge aria-hidden="true" />
                    KPIs
                  </Button>
                </SheetTrigger>
                <SheetContent className="flex flex-col gap-4">
                  <SheetHeader>
                    <div className="flex items-center gap-2">
                      <SheetTitle>Run KPIs</SheetTitle>
                      <Badge variant={isSampleKpis ? 'warning' : 'success'} size="sm">
                        {isSampleKpis ? 'Sample estimate' : 'Stored run'}
                      </Badge>
                    </div>
                    <SheetDescription>
                      {label} · {realKpis ? 'stored run results' : 'estimate until the first run completes'}
                      {realKpis ? inputNotes : ''}
                    </SheetDescription>
                  </SheetHeader>
                  <Card className="overflow-hidden">
                    <div className="grid grid-cols-2 gap-px bg-(--border-subtle)">
                      {stats.map((stat) => (
                        <div key={stat.key} className="bg-(--surface-bg) p-4 last:odd:col-span-2">
                          <CardStat label={stat.label} value={stat.value} unit={stat.unit} />
                        </div>
                      ))}
                    </div>
                  </Card>
                </SheetContent>
              </Sheet>
            )}
          </div>
        ) : null
      }
    >
      {(hourly || data) && (
        <div className="flex h-full min-h-0 flex-col gap-2" data-battery-flows={(flowsOn && batteryFlows.data != null) || undefined}>
          <EnergyTimeSeriesChart
            // Stored runs use hourly samples; monthly previews stay in one window.
            labels={labels}
            series={series}
            referenceLines={referenceLines}
            height="100%"
            samplesPerDay={hourly ? 24 : undefined}
            startDate={startDate}
            className="min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0"
          />
          {flowsOn && batteryFlows.data && (
            <Text as="p" size="xs" tone="muted" role="status" className="shrink-0 px-3">
              {flows
                ? 'Battery flows are split by convention, not measured: PV serves the load first, then the battery, then the grid. The battery serves the load first. Totals cover the day or year shown.'
                : `Not split by direction. ${describeUnsplitFlows(batteryFlows.data)}`}
            </Text>
          )}
          {flowsOn && batteryFlows.failed && (
            <Alert
              variant="danger"
              description="The battery flows could not be loaded."
              action={<Button size="sm" variant="outline" onClick={batteryFlows.retry}>Retry</Button>}
              className="shrink-0"
            />
          )}
          {hourly?.dataUsed && <DataUsed items={hourly.dataUsed} />}
        </div>
      )}
    </ChartCard>
  );
}

interface IEnvironmentVisualizationClientProps {
  id: string;
}

async function downloadEnvironmentRun(envId: number, runId: number, token: string) {
  const blob = await apiFetchBlob(`/environments/${envId}/runs/${runId}/export?format=xlsx`, { token })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `run_${runId}_export.xlsx`
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

/** An explicit run link never falls back to another run or to estimates. */
function SavedEnvironmentRun({ envId, runId }: { envId: number; runId: number }) {
  const { data: session, status } = useSession()
  const token = session?.user?.accessToken
  const router = useRouter()
  const [run, setRun] = useState<EnvironmentRun | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (status === 'unauthenticated') {
      router.push('/auth/login')
      return
    }
    if (!token || !Number.isSafeInteger(runId) || runId < 1) return
    let active = true
    let timer: ReturnType<typeof setTimeout> | undefined
    async function refresh(accessToken: string) {
      try {
        const result = await getEnvironmentRun(accessToken, envId, runId)
        if (!active) return
        setRun(result)
        setError(null)
        if (result.status !== 'COMPLETED' && result.status !== 'FAILED') {
          timer = setTimeout(() => void refresh(accessToken), 2_000)
        }
      } catch {
        if (active) setError('This experiment run could not be loaded.')
      }
    }
    void refresh(token)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [attempt, envId, router, runId, status, token])

  const chartId = useId()
  const invalid = !Number.isSafeInteger(runId) || runId < 1
  if (!invalid && !run && !error) return <VisualizationLoadingSkeleton />
  const snapshot = { metadata: run?.input_metadata_snapshot ?? {} }
  const rows = extractStoredSimulationRows(snapshot)
  const selectedKpis = extractStoredRunConfig(snapshot).selectedKpis
  const scale = scaleOfRuns(run ? run.selected_simulation_ids.map((rowId) => extractHourlyRun(run, rowId)) : [])

  return (
    <div className="look-grid flex h-full min-h-0 flex-col gap-3 overflow-y-auto bg-(--surface-canvas) p-2.5">
      <header className="flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-xl border border-(--border-default) bg-(--surface-bg) px-3.5 py-2.5 shadow-none">
        <div className="flex items-center gap-2">
          <Link href={`/environments/${envId}/visualization`} variant="subtle" className="text-xs">All experiments</Link>
          {run && <Text as="h2" size="sm" weight="semibold">Run {run.id} · {run.algorithm}</Text>}
          {run && <Badge status={run.status.toLowerCase()} size="xs" />}
        </div>
        {run?.status === 'COMPLETED' && token && (
          <Button size="sm" variant="outline" onClick={() => {
            void downloadEnvironmentRun(envId, run.id, token).catch(() => setError('Failed to export this run.'))
          }}>
            <Download aria-hidden="true" />
            Download Excel
          </Button>
        )}
      </header>
      {invalid ? (
        <Alert variant="danger" title="Invalid experiment run ID" />
      ) : error && (
        <Alert variant="danger" description={error} action={!run || run.status === 'PENDING' || run.status === 'RUNNING' ? (
          <Button size="sm" variant="outline" onClick={() => setAttempt((value) => value + 1)}>Retry</Button>
        ) : undefined} />
      )}
      {run?.status === 'FAILED' && <Alert variant="danger" title="Experiment failed" description={run.error_message ?? undefined} />}
      {run && run.status !== 'COMPLETED' && run.status !== 'FAILED' && (
        <Alert variant="info" role="status" description="Results will appear automatically when the run finishes." />
      )}
      {run?.selected_simulation_ids.some((rowId) => extractHourlyRun(run, rowId)?.batteryResetDaily) && (
        <Alert variant="warning" title="Battery reset every day" description={BATTERY_RESET_EXPLANATION} />
      )}
      {run?.status === 'COMPLETED' && (
        <EnergyTimeSeriesLink key={run.id}>
          {run.selected_simulation_ids.map((rowId, index) => {
            const row = rows.find((entry) => entry.id === rowId)
            const hourly = extractHourlyRun(run, rowId)
            const kpis = getLatestCompletedRunForRow([run], rowId)?.kpis ?? null
            const label = row?.description || `Experiment ${rowId}`
            return (
              <Fragment key={rowId}>
                <div className={cn('shrink-0', CHART_MIN_CLASS, hourly && 'h-[calc(max(min(34rem,65vh),var(--chart-min))+var(--data-used))]')}>
                  <VisualizationChartCard
                    id={`${chartId}-${rowId}`}
                    label={label}
                    hourly={hourly}
                    data={null}
                    kpis={null}
                    realKpis={kpis}
                    selectedKpis={selectedKpis}
                    showSampleBadge={index === 0}
                  />
                </div>
                {hourly && (
                  <RunYear hourly={hourly} scale={scale} name={run.selected_simulation_ids.length > 1 ? label : undefined} chartId={`${chartId}-${rowId}`} />
                )}
              </Fragment>
            )
          })}
          {run.selected_simulation_ids.length === 0 && <EmptyState title="No experiment results stored" />}
        </EnergyTimeSeriesLink>
      )}
    </div>
  )
}

export function EnvironmentVisualizationClient({ id }: IEnvironmentVisualizationClientProps) {
  const searchParams = useSearchParams()
  const runId = searchParams.get('runId') ?? searchParams.get('run_id')
  if (runId !== null) return <SavedEnvironmentRun key={`${id}:${runId}`} envId={Number(id)} runId={Number(runId)} />
  return <EnvironmentVisualizationOverview id={id} />
}

function EnvironmentVisualizationOverview({ id }: IEnvironmentVisualizationClientProps) {
  const envId = Number(id);
  const { data: session, status } = useSession();
  const router = useRouter();
  const searchParams = useSearchParams();

  const [env, setEnv] = useState<Environment | null>(null);
  const [sims, setSims] = useState<FlatSim[]>([]);
  const [environmentRuns, setEnvironmentRuns] = useState<EnvironmentRun[]>([]);
  const [loading, setLoading] = useState(true);
  /** Non-null while waiting for a RUNNING/QUEUED run to finish. */
  const [pollingRunId, setPollingRunId] = useState<number | null>(null);
  /** ID of the most recently dispatched run (overrides derived primaryRunId while in flight). */
  const [dispatchedRunId, setDispatchedRunId] = useState<number | null>(null);
  /** Error message from a FAILED run. */
  const [runError, setRunError] = useState<string | null>(null);
  const [isPlotting, setIsPlotting] = useState(false);
  const chartId = useId();
  const [comparisonMode, setComparisonMode] = useState(true);
  const [selectedPrimaryId, setSelectedPrimaryId] = useState<string>("");
  const [selectedSecondaryId, setSelectedSecondaryId] = useState<string>("");
  const { setHeaderState, clearHeaderState } = useHeaderState();

  const token = session?.user?.accessToken ?? "";
  const storedRunConfig = extractStoredRunConfig(env ?? null);

  // ── Polling hook — only active while pollingRunId is non-null ──────────────
  const runState = useEnvironmentRun(token || null, envId, pollingRunId);
  const [prevRunStatus, setPrevRunStatus] = useState(runState.status);
  if (prevRunStatus !== runState.status) {
    setPrevRunStatus(runState.status);
    if (runState.status === 'FAILED') {
      setRunError(runState.error ?? 'Experiment failed.');
      setPollingRunId(null);
    }
  }

  // When polling reports COMPLETED, do a final fetch to grab the series data.
  useEffect(() => {
    if (runState.status !== 'COMPLETED' || !token || pollingRunId == null) return;
    let cancelled = false;
    void getEnvironmentRun(token, envId, pollingRunId).then(
      (run) => {
        if (cancelled) return;
        setPollingRunId(null);
        setEnvironmentRuns((current) => {
          const remaining = current.filter((entry) => entry.id !== run.id);
          return [run, ...remaining];
        });
      },
      () => {
        if (cancelled) return;
        setPollingRunId(null);
        setRunError('The run finished, but its results could not be loaded.');
      },
    );
    return () => {
      cancelled = true;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runState.status]);


  useEffect(() => {
    if (status === "unauthenticated") {
      router.push("/auth/login");
      return;
    }
    if (status !== "authenticated" || !token) return;

    let cancelled = false;

    async function loadData() {
      const [nextEnv, scenarios, nextRuns] = await Promise.all([
        getEnvironment(token, envId),
        getScenarios(token, envId),
        listEnvironmentRuns(token, envId),
      ]);

      const perScenario = await Promise.all(
        scenarios.map(async (scenario): Promise<FlatSim[]> => {
          try {
            const strategies = await apiFetch<{ id: number }[]>(
              `/scenarios/${scenario.id}/strategies`,
              { token },
            );
            const perStrategy = await Promise.all(
              strategies.map(async (strategy): Promise<FlatSim[]> => {
                const stratSims = await apiFetch<
                  Array<{
                    id: number;
                    status: string;
                    kpis: SimKpis | null;
                    pv_factor: number;
                    bess_factor: number;
                  }>
                >(`/strategies/${strategy.id}/simulations`, { token });

                return stratSims
                  .filter((sim) => sim.status === "COMPLETED")
                  .map((sim) => ({ ...sim, scenario_name: scenario.name }));
              }),
            );
            return perStrategy.flat();
          } catch {
            // leave empty when no strategies/simulations exist yet
            return [];
          }
        }),
      );
      const flat = perScenario.flat();

      if (cancelled) return;

      setEnvironmentRuns(nextRuns);

      setEnv(nextEnv);
      setSims(flat);

      const options = buildSimulationOptions(
        extractStoredSimulationRows(nextEnv),
        flat,
      );
      const runConfig = extractStoredVisualizationRunState(nextEnv);
      const requestedPrimary = searchParams.get("primary") ?? runConfig.selectedIds?.[0] ?? "";
      const requestedSecondary = searchParams.get("secondary") ?? runConfig.selectedIds?.[1] ?? "";
      const primaryId =
        options.find((option) => option.id === requestedPrimary)?.id ??
        options[0]?.id ??
        "";
      const secondaryId =
        options.find((option) => option.id === requestedSecondary)?.id ??
        options.find((option) => option.id !== primaryId)?.id ??
        primaryId;

      setSelectedPrimaryId(primaryId);
      setSelectedSecondaryId(secondaryId);
    }

    loadData()
      .catch(() => {
        if (!cancelled) router.push("/dashboard");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [envId, router, searchParams, status, token]);

  const simulationOptions = useMemo(
    () =>
      env ? buildSimulationOptions(extractStoredSimulationRows(env), sims) : [],
    [env, sims],
  );

  const primaryOption =
    simulationOptions.find((option) => option.id === selectedPrimaryId) ??
    simulationOptions[0] ??
    null;
  const secondaryOption =
    simulationOptions.find((option) => option.id === selectedSecondaryId) ??
    simulationOptions[1] ??
    primaryOption;

  const selectedBuilding = primaryOption ? primaryOption.label.slice(0, 1).toUpperCase() : "F";
  const buildingName = env
    ? extractStoredBuildingInfo(env, "", env.name).name
    : null;
  const buildingDisplayName =
    typeof buildingName === "string" && buildingName.trim().length > 0
      ? buildingName
      : env?.name || selectedBuilding;

  const derivedRunData = useMemo(() => {
    const nextKpis: Record<string, EnvironmentRunKpis> = {}
    const nextHourly: Record<string, HourlyRun> = {}
    const selectedIds = [selectedPrimaryId, comparisonMode ? selectedSecondaryId : ''].filter(Boolean)
    const currentRows = env ? extractStoredSimulationRows(env) : []

    for (const rowId of selectedIds) {
      const latestCompleted = getLatestCompletedRunForRow(environmentRuns, rowId)
      if (!latestCompleted) continue
      if (latestCompleted.kpis) {
        nextKpis[rowId] = latestCompleted.kpis
      }
      const run = environmentRuns.find((entry) => entry.id === latestCompleted.runId)
      const hourly = run ? extractHourlyRun(run, rowId, currentRows.find((row) => row.id === rowId)) : null
      if (hourly) {
        nextHourly[rowId] = hourly
      }
    }

    const primaryRun = selectedPrimaryId
      ? getLatestCompletedRunForRow(environmentRuns, selectedPrimaryId)
      : null

    return {
      runKpis: Object.keys(nextKpis).length > 0 ? nextKpis : null,
      hourlyRuns: Object.keys(nextHourly).length > 0 ? nextHourly : null,
      primaryRunId: primaryRun?.runId ?? null,
    }
  }, [comparisonMode, env, environmentRuns, selectedPrimaryId, selectedSecondaryId])

  const runKpis = isPlotting || pollingRunId != null ? null : derivedRunData.runKpis
  const hourlyRuns = isPlotting || pollingRunId != null ? null : derivedRunData.hourlyRuns
  const activeRunId = derivedRunData.primaryRunId ?? dispatchedRunId

  // The monthly preview only draws while a simulation has no hourly run.
  const primaryData = useMemo(
    () => generateChartData(1, primaryOption?.pvFactor ?? 1, primaryOption?.batteryScale ?? 1),
    [primaryOption],
  );
  const secondaryData = useMemo(
    () => generateChartData(2, secondaryOption?.pvFactor ?? 1.2, secondaryOption?.batteryScale ?? 0.9),
    [secondaryOption],
  );
  const primaryHourly = hourlyRuns?.[selectedPrimaryId] ?? null;
  const secondaryHourly = hourlyRuns?.[selectedSecondaryId] ?? null;
  const comparing = comparisonMode && secondaryOption != null
  const scale = useMemo(
    () => scaleOfRuns([primaryHourly, comparing ? secondaryHourly : null]),
    [primaryHourly, comparing, secondaryHourly],
  )

  useEffect(() => {
    if (!env) return;
    setHeaderState({
      title: "Visualization",
      parentTitle: env.name,
      meta: null,
    });
    return () => clearHeaderState();
  }, [clearHeaderState, env, setHeaderState]);

  async function handlePlot() {
    if (!env || !token || isPlotting) return;

    const simIds = comparisonMode
      ? [selectedPrimaryId, selectedSecondaryId].filter(Boolean)
      : [selectedPrimaryId].filter(Boolean);

    if (simIds.length === 0) return;

    setIsPlotting(true);
    setRunError(null);

    try {
      const run = await createEnvironmentRun(token, envId, {
        algorithm: storedRunConfig.algorithm || 'troef_milp',
        selected_simulation_ids: simIds,
        input_metadata_snapshot: (env.metadata as Record<string, unknown>) ?? {},
      });
      setDispatchedRunId(run.id);

      // If backend ran synchronously (no Celery), results are already in the response
      if (run.result_summary != null) {
        setEnvironmentRuns((current) => [run, ...current.filter((entry) => entry.id !== run.id)]);
      } else {
        // Celery dispatched — poll for completion
        setPollingRunId(run.id);
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        router.push("/auth/login");
        return;
      }
      setRunError('Failed to start experiment. Please try again.');
    } finally {
      setIsPlotting(false);
    }
  }

  if (status === "loading" || loading) {
    return <VisualizationLoadingSkeleton />;
  }

  if (!env) return null;


  const handleExportXlsx = async () => {
    if (!activeRunId || !token) return

    try {
      await downloadEnvironmentRun(envId, activeRunId, token)
    } catch (error) {
      setRunError(error instanceof Error ? error.message : 'Failed to export run.')
    }
  };

  const handleExportPdf = () => { window.print(); };

  /** Year cards follow the charts, which then leave a strip of them in view. */
  const hasYear = [primaryHourly, comparing ? secondaryHourly : null].some(
    (run) => run != null && run.series.demand.length >= MIN_OVERVIEW_HOURS,
  )
  const primaryRealKpis = runKpis?.[selectedPrimaryId] ?? null
  const secondaryRealKpis = runKpis?.[selectedSecondaryId] ?? null
  const showingSamplePreview =
    primaryOption != null && (!primaryHourly || (comparing && !secondaryHourly))
  const runInProgress =
    pollingRunId != null && (runState.status === 'RUNNING' || runState.status === 'QUEUED' || runState.status === 'PENDING')

  return (
    <div className="look-grid flex h-full min-h-0 flex-col gap-3 bg-(--surface-canvas) p-2.5">
      {/* ── Top workbench toolbar card ── */}
      <div className="flex shrink-0 flex-wrap items-center gap-2 rounded-xl border border-(--border-default) bg-(--surface-bg) px-3.5 py-2.5 shadow-none">
        <Text size="xs" weight="semibold" truncate className="hidden max-w-48 text-(--text-default) sm:block">
          {buildingDisplayName}
        </Text>

        {simulationOptions.length > 0 && (
          <>
            <Select value={selectedPrimaryId} onValueChange={setSelectedPrimaryId}>
              <SelectTrigger className={TOOLBAR_SELECT_CLASS} aria-label="Primary experiment">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {simulationOptions.map((o) => (
                  <SelectItem key={o.id} value={o.id}>{o.label}</SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Button
              type="button"
              variant={comparisonMode ? 'secondary' : 'outline'}
              size="sm"
              onClick={() => setComparisonMode((prev) => !prev)}
              aria-pressed={comparisonMode}
              className={cn(comparisonMode && 'border border-transparent')}
            >
              Compare
            </Button>

            {comparisonMode && (
              <Select value={selectedSecondaryId} onValueChange={setSelectedSecondaryId}>
                <SelectTrigger className={TOOLBAR_SELECT_CLASS} aria-label="Secondary experiment">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {simulationOptions.map((o) => (
                    <SelectItem key={o.id} value={o.id}>{o.label}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button type="button" variant="outline" size="sm">
                <Download aria-hidden="true" />
                Export
                <ChevronDown aria-hidden="true" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="shadow-none">
              <DropdownMenuItem disabled={!activeRunId} onSelect={() => void handleExportXlsx()}>
                Download Excel
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={handleExportPdf}>Download PDF</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>

          <Button
            type="button"
            onClick={handlePlot}
            disabled={isPlotting || simulationOptions.length === 0}
            size="sm"
            loading={isPlotting}
          >
            {!isPlotting && <Play aria-hidden="true" />}
            {isPlotting ? 'Running…' : 'Plot'}
          </Button>
        </div>
      </div>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-y-auto">
        {runInProgress && (
          <Alert
            variant="info"
            role="status"
            aria-live="polite"
            icon={<Spinner size="xs" />}
            description="Experiment in progress — results will appear automatically when ready."
          />
        )}
        {runError != null && <Alert variant="danger" title="Experiment failed" description={runError} />}
        {showingSamplePreview && (
          <Alert
            variant="warning"
            title="Sample preview data"
            description="Showing estimated preview profiles and KPIs until you run Plot on this environment."
          />
        )}
        {(primaryHourly?.batteryResetDaily || (comparing && secondaryHourly?.batteryResetDaily)) && (
          <Alert variant="warning" title="Battery reset every day" description={BATTERY_RESET_EXPLANATION} />
        )}

        {primaryOption ? (
          <>
            {comparing && secondaryOption && (
              <ComparisonDeltaStrip
                primaryLabel={primaryOption.label}
                secondaryLabel={secondaryOption.label}
                primaryKpis={primaryOption.kpis}
                primaryRealKpis={primaryRealKpis}
                secondaryKpis={secondaryOption.kpis}
                secondaryRealKpis={secondaryRealKpis}
              />
            )}
            <EnergyTimeSeriesLink key={envId}>
              <div className={cn('grid gap-3', hasYear ? 'min-h-[calc(100%-4rem)] shrink-0' : 'flex-1', CHART_MIN_CLASS, comparing ? 'grid-rows-[repeat(2,minmax(calc(var(--chart-min)+var(--data-used)),1fr))]' : 'grid-rows-[minmax(calc(var(--chart-min)+var(--data-used)),1fr)]')}>
                  <VisualizationChartCard
                    id={`${chartId}-primary`}
                    data={primaryData}
                    hourly={primaryHourly}
                    kpis={primaryOption.kpis}
                    realKpis={primaryRealKpis}
                    selectedKpis={storedRunConfig.selectedKpis}
                    label={primaryOption.label}
                  />
                  {comparing && (
                    <VisualizationChartCard
                      id={`${chartId}-secondary`}
                      data={secondaryData}
                      hourly={secondaryHourly}
                      kpis={secondaryOption.kpis}
                      realKpis={secondaryRealKpis}
                      selectedKpis={storedRunConfig.selectedKpis}
                      label={secondaryOption.label}
                      showSampleBadge={!primaryHourly?.sampleInputs}
                    />
                  )}
              </div>
              {primaryHourly && (
                <RunYear hourly={primaryHourly} scale={scale} name={comparing ? primaryOption.label : undefined} chartId={`${chartId}-primary`} />
              )}
              {comparing && secondaryHourly && (
                <RunYear hourly={secondaryHourly} scale={scale} name={secondaryOption.label} chartId={`${chartId}-secondary`} />
              )}
            </EnergyTimeSeriesLink>
          </>
        ) : (
          <div className="flex flex-1 rounded-xl border border-(--border-default) bg-(--surface-bg) p-3.5 shadow-none">
            <EmptyState
              variant="dashed"
              icon={<BarChart3 aria-hidden="true" />}
              className="flex-1"
              title="No experiments to visualize"
              description="Create an experiment for this environment first, then plot its results here."
              action={
                <Button asChild size="sm">
                  <NextLink href={`/environments/${envId}`}>Open environment</NextLink>
                </Button>
              }
            />
          </div>
        )}
      </div>
    </div>
  );
}
