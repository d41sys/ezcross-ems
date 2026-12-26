'use client'

import { useMemo } from 'react'
import type { EChartsOption } from 'echarts'
import { EChartsBase } from '@/components/charts/echarts-base'
import { useChartTheme } from '@/hooks/use-chart-theme'
import type { ExplanationArtifact } from '@/types/explanation-artifact'
import { Alert, ChartCard, Legend, Text } from '@/components/ui'
import { useExplanationBlocks } from './use-explanation-blocks'
import { DISPATCH_FAILED, useDispatch } from './use-dispatch'
import { DispatchChart } from './dispatch-chart'
import { ConstraintSlackChart, ObjectiveChart, barChartHeight } from './evidence-charts'
import { humanize, payloadOf, type ConstraintRow, type ObjectivePayload } from './evidence'

interface OptimisationEvidenceProps {
  artifact: ExplanationArtifact
  experimentId: number
}

const BLOCKS = ['objective_decomposition', 'constraint_activity']

/**
 * Expert optimisation workspace: whether the breakdown reconciles, the cost terms and the
 * constraint slacks side by side at one height, then the dispatch schedule the solver produced and
 * per-building margins when the run recorded them.
 */
export function OptimisationEvidence({ artifact, experimentId }: OptimisationEvidenceProps) {
  const { blocks, status, retry } = useExplanationBlocks(artifact.id, BLOCKS)
  const dispatch = useDispatch(experimentId)
  const objPayload = payloadOf<ObjectivePayload>(blocks.objective_decomposition)
  const rows = useMemo(() => payloadOf<{ constraints?: ConstraintRow[] }>(blocks.constraint_activity)?.constraints ?? [], [blocks.constraint_activity])
  const total = objPayload?.total ?? 0
  const terms = useMemo(
    () => Object.entries(objPayload?.components ?? {}).map(([name, value]) => ({ name, value, share: Math.abs(value) / (Math.abs(total) || 1) })),
    [objPayload, total],
  )
  const buildings = useMemo(
    () => Object.entries(objPayload?.building_breakdown ?? {}).map(([name, v]) => ({ name: humanize(name), imports: v.imports, exports: v.exports })),
    [objPayload],
  )
  const hasObjective = terms.length > 0
  const reconciliation = objPayload?.recomputed_total == null
    ? null
    : (() => {
        const diff = Math.abs(objPayload.recomputed_total - total)
        return { ok: diff <= Math.max(0.01, Math.abs(total) * 0.001), drift: diff, recomputed: objPayload.recomputed_total }
      })()
  // Both cards in the row share one plot height so neither leaves a gap under its chart.
  const rowHeight = barChartHeight(Math.max(terms.length, rows.length, 4))
  const common = { loading: status === 'loading', error: status === 'error' ? 'Solver evidence could not be loaded.' : undefined, onRetry: retry }
  // No solver evidence at all: one honest notice instead of two empty cards side by side.
  const noSolverEvidence = status === 'ready' && !hasObjective && rows.length === 0

  return (
    <div className="flex flex-col gap-4">
      {hasObjective && (
        reconciliation ? (
          <Alert
            variant={reconciliation.ok ? 'success' : 'warning'}
            description={
              reconciliation.ok
                ? `Reconciled: per-term sum matches the solver objective €${total.toFixed(2)} (drift €${reconciliation.drift.toFixed(4)}).`
                : `Reconciliation drift €${reconciliation.drift.toFixed(4)} between per-term sum (€${reconciliation.recomputed.toFixed(2)}) and solver objective (€${total.toFixed(2)}) — treat the breakdown as approximate.`
            }
          />
        ) : (
          <Alert description="The per-term sum was not recorded for this explanation, so the breakdown cannot be checked against the solver objective. Press Recompute to record it." />
        )
      )}

      {noSolverEvidence ? (
        <Alert
          title="Solver evidence not recorded"
          description={`This run's results carry no per-term objective and no constraint slacks, so there is nothing to decompose.${dispatch != null && dispatch.length > 0 ? ' The dispatch schedule below is what the solver produced.' : ''}`}
        />
      ) : (
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <ChartCard
          title="Objective decomposition"
          description={hasObjective ? `Solver objective €${total.toFixed(2)} by cost term` : 'Per-term contribution to the solver objective'}
          actions={<Text variant="eyebrow" size="xs" tone="muted">EUR</Text>}
          height={rowHeight}
          empty={hasObjective ? false : 'No objective decomposition was recorded for this run.'}
          {...common}
        >
          <ObjectiveChart terms={terms} height={rowHeight} />
        </ChartCard>
        <ChartCard
          title="Constraint activity"
          description="Remaining headroom per limit; binding = zero slack"
          legend={[
            { label: 'Binding', color: 'var(--danger-solid)' },
            { label: 'Active', color: 'var(--warning-solid)' },
            { label: 'Headroom', color: 'var(--success-solid)' },
          ]}
          actions={<Text variant="eyebrow" size="xs" tone="muted">kWh</Text>}
          height={rowHeight}
          empty={rows.length > 0 ? false : 'No constraint activity was recorded for this run.'}
          {...common}
        >
          <ConstraintSlackChart rows={rows} height={rowHeight} />
        </ChartCard>
      </div>
      )}

      {dispatch === null && <Alert variant="danger" description={DISPATCH_FAILED} />}
      {dispatch != null && dispatch.length > 0 && (
        <ChartCard title="Dispatch schedule" description="Demand, PV, grid import and battery as scheduled by the solver" height="fill">
          <DispatchChart data={dispatch} height={280} />
        </ChartCard>
      )}

      {buildings.length > 0 && (
        <ChartCard
          title="Per-building margin"
          description="Import vs export contribution per building"
          actions={<Text variant="eyebrow" size="xs" tone="muted">EUR</Text>}
          legend={<Legend items={[{ label: 'Import margin', color: 'var(--status-blue)' }, { label: 'Export margin', color: 'var(--warning-solid)' }]} />}
          height={Math.max(180, buildings.length * 20 + 60)}
        >
          <BuildingMarginChart data={buildings} />
        </ChartCard>
      )}
    </div>
  )
}

/* ── Per-building margin: grouped import/export bars ─────────────────────── */

function BuildingMarginChart({ data }: { data: Array<{ name: string; imports: number; exports: number }> }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => ({
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: unknown) =>
        (params as Array<{ seriesName: string; value: number }>).map(p => `${p.seriesName}: <strong>€${p.value.toFixed(2)}</strong>`).join('<br/>'),
    },
    grid: { left: 8, right: 8, top: 8, bottom: 8, containLabel: true },
    xAxis: { type: 'category', data: data.map(d => d.name), axisLabel: { fontSize: 9, interval: 0, rotate: data.length > 6 ? 30 : 0 } },
    yAxis: { type: 'value', axisLabel: { fontSize: 9 } },
    series: [
      { name: 'Import margin', type: 'bar', data: data.map(d => d.imports), barMaxWidth: 18, itemStyle: { borderRadius: [3, 3, 0, 0], color: ct.status.blue } },
      { name: 'Export margin', type: 'bar', data: data.map(d => d.exports), barMaxWidth: 18, itemStyle: { borderRadius: [3, 3, 0, 0], color: ct.warning } },
    ],
  }), [data, ct])
  return <EChartsBase option={option} height={Math.max(180, data.length * 20 + 60)} />
}
