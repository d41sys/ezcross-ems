'use client'

import { Play, Trash2, BarChart2, RefreshCw } from '@/components/ui/solar-icons'
import type { EChartsOption } from 'echarts'
import { EChartsBase } from '@/components/charts/echarts-base'
import { EnergyTimeSeriesChart } from '@/components/charts/energy-time-series-chart'
import { useChartTheme, type ChartStatusKey } from '@/hooks/use-chart-theme'
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardStat,
  CardTitle,
  ChartCard,
  EmptyState,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
  Text,
} from '@/components/ui'
import { cn } from '@/lib/utils'
import type { Scenario, SimulationResult } from '../types'

/** Per-scenario series colours (`--status-*` tokens), cycled by scenario index. */
const SCENARIO_STATUS_KEYS: readonly ChartStatusKey[] = ['blue', 'violet', 'green', 'yellow', 'red', 'indigo']

/** DOM colour (CSS var); canvas series use the resolved `useChartTheme().status` value. */
function scenarioColor(idx: number): string {
  return `var(--status-${SCENARIO_STATUS_KEYS[idx % SCENARIO_STATUS_KEYS.length]})`
}

interface Props {
  scenarios: Scenario[]
  onRun: (id: string) => void
  onRunAll: () => void
  onDelete: (id: string) => void
}

export function ScenarioPanel({ scenarios, onRun, onRunAll, onDelete }: Props) {
  const withResults = scenarios.filter((s): s is Scenario & { result: SimulationResult } =>
    s.result !== null && s.result.status === 'success',
  )
  const anyRunning  = scenarios.some((s) => s.running)

  if (scenarios.length === 0) {
    return (
      <div className="flex h-full items-center justify-center bg-(--surface-subtle)">
        <EmptyState
          className="max-w-xs"
          icon={<BarChart2 className="size-5" aria-hidden />}
          title="No scenarios yet"
          description={
            <>
              Configure the system in the Designer tab, then click <Text as="span" weight="semibold">+ Scenario</Text> to save a configuration.
            </>
          }
        />
      </div>
    )
  }

  return (
    <div className="flex flex-col h-full overflow-hidden bg-(--surface-subtle)">
      {/* ── Top bar ── */}
      <div className="flex shrink-0 items-center gap-3 border-b border-(--border-subtle) bg-(--surface-bg) px-5 py-2.5">
        <Text size="sm" tone="muted">
          <Text as="span" mono weight="semibold">{scenarios.length}</Text> scenario{scenarios.length !== 1 ? 's' : ''}
          {withResults.length > 0 && (
            <Text as="span" weight="medium" className="ml-1.5 text-(--success-foreground)">
              · <Text as="span" mono>{withResults.length}</Text> with results
            </Text>
          )}
        </Text>
        <div className="flex-1" />
        <Button size="sm" onClick={onRunAll} loading={anyRunning}>
          {!anyRunning && <Play fill="currentColor" aria-hidden />}
          Run all
        </Button>
      </div>

      <div className="@container flex flex-1 flex-col gap-6 overflow-y-auto p-5">
        {/* ── Scenario cards ── */}
        <div className="grid grid-cols-1 gap-4 @2xl:grid-cols-2 @5xl:grid-cols-3">
          {scenarios.map((s, idx) => (
            <ScenarioCard
              key={s.id}
              scenario={s}
              color={scenarioColor(idx)}
              onRun={() => onRun(s.id)}
              onDelete={() => onDelete(s.id)}
            />
          ))}
        </div>

        {/* ── Comparison section ── */}
        {withResults.length >= 2 && (
          <ComparisonSection scenarios={withResults} />
        )}
      </div>
    </div>
  )
}

// ── Scenario card ─────────────────────────────────────────────────────────────
interface CardProps {
  scenario: Scenario
  color: string
  onRun: () => void
  onDelete: () => void
}

function ScenarioCard({ scenario: s, color, onRun, onDelete }: CardProps) {
  const ok = s.result?.status === 'success' ? s.result : null
  const failed = s.result?.status === 'error' ? s.result : null
  return (
    <Card className="flex flex-col">
      <CardHeader
        action={
          <Button variant="ghost" size="icon" onClick={onDelete} aria-label="Delete scenario">
            <Trash2 aria-hidden />
          </Button>
        }
      >
        <div className="flex min-w-0 items-center gap-2">
          <div className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: color }} aria-hidden />
          <CardTitle className="truncate">{s.name}</CardTitle>
        </div>
      </CardHeader>

      <CardContent className="flex flex-1 flex-col gap-4">
        <div className="flex flex-wrap gap-1.5">
          {s.hasPv && s.nodeStates.pv?.enabled && (
            <Badge variant="pv_generation" size="sm" mono>{`PV ${s.nodeStates.pv.capacity_kw} kWp`}</Badge>
          )}
          {!s.hasPv && <Badge size="sm" mono>No PV</Badge>}
          {s.hasBess && s.nodeStates.bess?.enabled && (
            <Badge variant="info" size="sm" mono>{`BESS ${s.nodeStates.bess.storage_kwh} kWh`}</Badge>
          )}
          {!s.hasBess && <Badge size="sm" mono>No BESS</Badge>}
          {s.hasHeatPump && s.nodeStates.heatPump?.enabled && (
            <Badge variant="danger" size="sm" mono>{`HP COP ${s.nodeStates.heatPump.efficiency}`}</Badge>
          )}
          {s.hasBoiler && s.nodeStates.boiler?.enabled && (
            <Badge variant="heat_demand" size="sm" mono>{`Boiler ${s.nodeStates.boiler.capacity_kw} kW`}</Badge>
          )}
        </div>

        {ok && (
          <div className="grid grid-cols-2 gap-x-4 gap-y-3">
            <CardStat label="Self-sufficiency" value={ok.self_sufficiency_pct.toFixed(0)} unit="%" tone="success" />
            <CardStat label="Self-consumption" value={ok.self_consumption_pct.toFixed(0)} unit="%" tone="warning" />
            <CardStat label="PV generation" value={(ok.annual_pv_kwh / 1000).toFixed(1)} unit="MWh" tone="yellow" />
            <CardStat label="Grid import" value={(ok.grid_import_kwh / 1000).toFixed(1)} unit="MWh" tone="blue" />
            <CardStat label="BESS cycles" value={ok.annual_bess_cycles} unit="/yr" tone="violet" />
          </div>
        )}
        {failed?.message && <Alert variant="danger" title="Run failed" description={failed.message} />}
      </CardContent>

      <CardFooter>
        {ok ? (
          <Button variant="outline" size="sm" onClick={onRun} loading={s.running} className="w-full">
            {!s.running && <RefreshCw aria-hidden />} Re-run
          </Button>
        ) : (
          <Button size="sm" onClick={onRun} loading={s.running} className="w-full">
            {s.running ? 'Running…' : <><Play fill="currentColor" aria-hidden /> Run simulation</>}
          </Button>
        )}
      </CardFooter>
    </Card>
  )
}

// ── Comparison section ─────────────────────────────────────────────────────────
type ScenarioWithResult = Scenario & { result: SimulationResult }

const TABLE_ROWS: { label: string; fmt: (r: SimulationResult) => string; higherBetter: boolean }[] = [
  { label: 'Self-sufficiency',  fmt: (r) => `${r.self_sufficiency_pct.toFixed(0)}%`,           higherBetter: true  },
  { label: 'Self-consumption',  fmt: (r) => `${r.self_consumption_pct.toFixed(0)}%`,           higherBetter: true  },
  { label: 'PV generation',     fmt: (r) => `${(r.annual_pv_kwh/1000).toFixed(1)} MWh`,        higherBetter: true  },
  { label: 'Grid import',       fmt: (r) => `${(r.grid_import_kwh/1000).toFixed(1)} MWh`,      higherBetter: false },
  { label: 'Grid export',       fmt: (r) => `${(r.grid_export_kwh/1000).toFixed(1)} MWh`,      higherBetter: false },
  { label: 'BESS cycles / yr',  fmt: (r) => `${r.annual_bess_cycles}`,                         higherBetter: false },
  { label: 'Heat pump heat',    fmt: (r) => `${(r.heat_pump_heat_kwh/1000).toFixed(1)} MWh`,   higherBetter: true  },
]

function buildBarData(scenarios: ScenarioWithResult[]) {
  return [
    { metric: 'Self-sufficiency', ...Object.fromEntries(scenarios.map((s) => [s.name, +s.result.self_sufficiency_pct.toFixed(1)])) },
    { metric: 'Self-consumption',  ...Object.fromEntries(scenarios.map((s) => [s.name, +s.result.self_consumption_pct.toFixed(1)])) },
  ]
}

/** 25 hourly samples: midnight to midnight, so the last step closes the day. */
const BESS_HOURS = Array.from({ length: 25 }, (_, h) => `${String(h).padStart(2, '0')}:00`)

function ComparisonSection({ scenarios }: { scenarios: ScenarioWithResult[] }) {
  const barData  = buildBarData(scenarios)
  const hasBess  = scenarios.some((s) => s.result.annual_bess_cycles > 0)
  const chartTheme = useChartTheme()
  const seriesColor = (idx: number) => chartTheme.status[SCENARIO_STATUS_KEYS[idx % SCENARIO_STATUS_KEYS.length]]

  const bestIdx = (row: typeof TABLE_ROWS[0]) => {
    const vals = scenarios.map((s) => {
      const raw = row.fmt(s.result)
      return parseFloat(raw.replace(/[^0-9.-]/g, ''));
    })
    const best = row.higherBetter ? Math.max(...vals) : Math.min(...vals)
    return vals.indexOf(best)
  }

  return (
    <section aria-label="Scenario comparison" className="flex flex-col gap-4">
      <div className="flex items-center gap-2">
        <BarChart2 size={14} className="text-(--text-soft)" aria-hidden />
        <Text variant="eyebrow">Scenario comparison</Text>
        <Text size="sm" tone="soft"><Text as="span" mono>{scenarios.length}</Text> scenarios</Text>
      </div>
      {/* Row 1: Energy independence + BESS 24h */}
      <div className="grid grid-cols-1 gap-4 @4xl:grid-cols-2">
        <ChartCard
          title="Energy independence (%)"
          legend={scenarios.map((s, idx) => ({
            label: s.name,
            color: seriesColor(idx),
            shape: 'square' as const,
          }))}
          height={180}
        >
          <EChartsBase
            option={{
              grid: { top: 8, right: 8, bottom: 24, left: 32 },
              xAxis: {
                type: 'category',
                data: barData.map((d) => d.metric),
                axisLabel: { fontSize: 10, color: chartTheme.axisColor },
                axisLine: { show: false },
                axisTick: { show: false },
              },
              yAxis: {
                type: 'value',
                min: 0,
                max: 100,
                axisLabel: {
                  fontSize: 10,
                  color: chartTheme.axisColor,
                  formatter: (v: number) => `${v}%`,
                },
                splitLine: { lineStyle: { color: chartTheme.gridColor } },
              },
              tooltip: {
                trigger: 'axis',
                formatter: (params) => {
                  const list = Array.isArray(params) ? params : [params]
                  return list
                    .map((p) => `${String(p.seriesName)}: ${String(p.value)}%`)
                    .join('<br/>')
                },
              },
              series: scenarios.map((s, idx) => ({
                name: s.name,
                type: 'bar' as const,
                data: barData.map((d) => (d as Record<string, unknown>)[s.name] as number),
                itemStyle: {
                  color: seriesColor(idx),
                  borderRadius: [3, 3, 0, 0],
                },
                barMaxWidth: 40,
              })),
            } satisfies EChartsOption}
            height={180}
          />
        </ChartCard>

        <ChartCard
          title="Battery state of charge — 24h (%)"
          empty={!hasBess ? 'Add BESS to a scenario to see the 24h charge/discharge profile.' : false}
          height={240}
        >
          <EnergyTimeSeriesChart
            labels={BESS_HOURS}
            series={scenarios.map((s, idx) => ({
              id: s.id,
              label: s.name,
              unit: '%',
              axis: 'state' as const,
              color: scenarioColor(idx),
              fillOpacity: 0,
              values: s.result.bess_soc_24h.slice(0, BESS_HOURS.length).map((value) => Math.round(value)),
            }))}
            referenceLines={[
              { axis: 'state', value: 80, label: 'Max SoC 80%' },
              { axis: 'state', value: 20, label: 'Min SoC 20%' },
            ]}
            className="h-full min-h-0 flex-1 rounded-token-lg border-0 bg-transparent p-0"
          />
        </ChartCard>
      </div>
      {/* Row 2: Full metrics table */}
      <Table framed>
          <TableHeader>
            <TableRow>
              <TableHead>Metric</TableHead>
              {scenarios.map((s, idx) => (
                <TableHead key={s.id} className="text-right font-semibold" style={{ color: scenarioColor(idx) }}>
                  {s.name}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {TABLE_ROWS.map((row) => {
              const bi = bestIdx(row)
              return (
                <TableRow key={row.label}>
                  <TableCell>{row.label}</TableCell>
                  {scenarios.map((s, i) => (
                    <TableCell key={s.id} numeric className={cn(
                      i === bi ? 'font-bold text-(--success-foreground)' : 'font-medium text-(--text-default)'
                    )}>
                      {row.fmt(s.result)}
                      {i === bi && <Text as="span" className="ml-1 text-(--success-foreground)">*</Text>}
                    </TableCell>
                  ))}
                </TableRow>
              );
            })}
          </TableBody>
      </Table>
    </section>
  );
}
