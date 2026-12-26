'use client'

import { useState, type ReactNode } from 'react'
import { ChevronDown } from '@/components/ui/solar-icons'
import type { ExplanationArtifact, ExplanationBlock, ExplanationSelection } from '@/types/explanation-artifact'
import { Alert, BarList, Button, Card, Collapse, EmptyState, Legend, Skeleton, Stack, Text } from '@/components/ui'
import { EnergyTimeSeriesChart, type EnergyTimeSeriesSeries } from '@/components/charts/energy-time-series-chart'
import { forecastSeries } from '@/components/charts/forecast-series'
import { cn } from '@/lib/utils'
import { DispatchChart } from './dispatch-chart'
import { DISPATCH_FAILED, useDispatch } from './use-dispatch'
import { useExplanationBlocks } from './use-explanation-blocks'
import { ConstraintSlackChart, DriverHourlyChart, HourlyErrorChart, ObjectiveChart, SensitivityChart } from './evidence-charts'
import {
  type ConstraintRow,
  type DriverPayload,
  type ObjectivePayload,
  type ResidualsPayload,
  type SensitivityPayload,
  type UncertaintyPayload,
  cohortAvailability,
  errorStats,
  formatPointTime,
  formatQuantity,
  highErrorThreshold,
  humanize,
  matchesCohort,
  payloadOf,
  workloadBlocks,
} from './evidence'

type Blocks = Record<string, ExplanationBlock | null>

/** One answered question: the claim, the numbers behind it, the chart that shows it, what to do with it. */
interface Answer {
  title: string
  headline: string
  stats?: KeyStatProps[]
  figure?: { title: string; units?: string; legend?: ReactNode; node: ReactNode }
  takeaways?: string[]
  /** Why the question cannot be answered for this run; replaces stats, figure and takeaways. */
  unavailable?: { title: string; description: string }
}

/**
 * Guided mode — answer-first: one question at a time, built only from the computed explanation
 * blocks. Headline claim → key numbers → the chart behind them → plain-language takeaways. When a
 * question cannot be answered the card says exactly why (not computed → Recompute; data genuinely
 * absent → what is missing).
 */
export function GuidedAnswer({ selection, artifact, experimentId }: {
  selection: ExplanationSelection
  artifact: ExplanationArtifact
  experimentId: number
}) {
  const { blocks, status, retry } = useExplanationBlocks(artifact.id, workloadBlocks(artifact.workload))

  if (status === 'error') {
    return (
      <Alert
        variant="danger"
        title="Evidence could not be loaded"
        description="The explanation blocks for this run failed to load."
        action={<Button type="button" size="sm" variant="outline" onClick={retry}>Retry</Button>}
      />
    )
  }
  const loading = status === 'loading'
  if (artifact.workload === 'optimisation') {
    return <GuidedOptimisation scope={selection.scope} blocks={blocks} loading={loading} experimentId={experimentId} />
  }
  return (
    <AnswerCard
      label="Guided forecast explanation"
      subtitle={artifact.target}
      answer={loading ? null : forecastAnswer(selection.scope, blocks)}
      fallbackTitle={FORECAST_TITLES[selection.scope] ?? FORECAST_TITLES.drivers}
    />
  )
}

/* ── Forecasting ──────────────────────────────────────────────────────────── */

const FORECAST_TITLES: Record<string, string> = {
  drivers: 'What drove this forecast?',
  baseline: 'How does it compare with the baseline?',
  counterfactual: 'What if an input changed?',
  reliability: 'Where is the forecast unreliable?',
}

const NOT_COMPUTED = (what: string) => ({
  title: `${what} not computed`,
  description: `This explanation was generated before ${what.toLowerCase()} existed. Press Recompute above to compute it from the run's validation data.`,
})

const pad = (hour: number) => `${String(hour).padStart(2, '0')}:00`
const num = (v: number | null | undefined) => formatQuantity(v, '')

function forecastAnswer(scope: string, blocks: Blocks): Answer {
  const title = FORECAST_TITLES[scope] ?? FORECAST_TITLES.drivers
  const residualsBlock = blocks.residuals ?? null
  const units = residualsBlock?.units ?? ''
  const res = payloadOf<ResidualsPayload>(residualsBlock)
  const summary = res?.summary
  const series = res?.series ?? []
  const noResiduals: Answer = { title, headline: 'No validation residuals were computed for this run.', unavailable: NOT_COMPUTED('Validation residuals') }

  if (scope === 'baseline') {
    if (!residualsBlock || summary?.mae == null) return noResiduals
    const base = res?.baseline
    const misses = [...series].filter(p => p.error != null).sort((a, b) => Math.abs(b.error!) - Math.abs(a.error!)).slice(0, 3)
    const missLine = misses.length > 0 ? [`Largest misses: ${misses.map(p => `${formatPointTime(p)} (${formatQuantity(Math.abs(p.error!), units)})`).join(', ')}.`] : []
    const chartSeries: EnergyTimeSeriesSeries[] = forecastSeries({ actual: series.map(p => p.actual), forecast: series.map(p => p.forecasted), unit: units })
    if (base) {
      chartSeries.push({ id: 'baseline', label: 'Baseline', unit: units, axis: 'power', color: 'var(--series-cat-3)', dashed: true, fillOpacity: 0, values: series.map(p => (p.baseline != null ? p.baseline : Number.NaN)) })
    }
    const figure = {
      title: base ? 'Actual, model forecast and baseline' : 'Actual vs model forecast',
      units,
      node: <EnergyTimeSeriesChart labels={series.map(formatPointTime)} series={chartSeries} height={260} className="rounded-token-lg border-0 bg-transparent p-0" />,
    }
    if (!base) {
      const bias = summary.mean_error != null && Math.abs(summary.mean_error) > summary.mae * 0.25
        ? [`Errors lean ${summary.mean_error > 0 ? 'high' : 'low'} (mean error ${formatQuantity(summary.mean_error, units)}): the model ${summary.mean_error > 0 ? 'over' : 'under'}-predicts on average.`]
        : []
      return {
        title,
        headline: base === null
          ? `This dataset has no reference (baseline) forecast column, so the model cannot be compared with one. On its own it misses by ${formatQuantity(summary.mae, units)} on an average step (MAE).`
          : `The model misses by ${formatQuantity(summary.mae, units)} on an average step (MAE). The baseline comparison was not computed for this explanation — press Recompute to add it.`,
        stats: [
          { label: 'MAE', value: num(summary.mae), unit: units, sublabel: 'Typical miss per step' },
          { label: 'RMSE', value: num(summary.rmse), unit: units, sublabel: 'Punishes large misses' },
          { label: 'Largest miss', value: num(summary.max_abs_error), unit: units, sublabel: misses[0] ? formatPointTime(misses[0]) : undefined },
        ],
        figure,
        takeaways: [`Use ${formatQuantity(summary.mae, units)} as the typical planning margin.`, ...bias, ...missLine],
      }
    }
    const skill = base.mae_skill
    const better = skill != null && skill > 0
    return {
      title,
      headline: `Over ${base.rows} steps the model misses by ${formatQuantity(base.model_mae, units)} (MAE) against ${formatQuantity(base.baseline_mae, units)} for the dataset's reference forecast — ${skill == null ? 'the baseline has no error to compare against' : better ? `${Math.round(skill * 100)}% lower error` : `${Math.round(-skill * 100)}% higher error`}.`,
      stats: [
        { label: 'Model MAE', value: num(base.model_mae), unit: units },
        { label: 'Baseline MAE', value: num(base.baseline_mae), unit: units },
        {
          label: 'Error vs baseline',
          value: skill != null ? `${skill > 0 ? '−' : '+'}${Math.abs(Math.round(skill * 100))}%` : '—',
          tone: skill == null ? 'default' : better ? 'success' : 'warning',
          sublabel: better ? 'Model beats the baseline' : 'Baseline is more accurate',
        },
      ],
      figure,
      takeaways: [
        better
          ? 'The model adds value over the reference forecast on these steps; prefer it for planning.'
          : 'The reference forecast is at least as accurate on these steps — the model does not yet beat it.',
        `RMSE, which punishes large misses harder, is ${formatQuantity(base.model_rmse, units)} for the model vs ${formatQuantity(base.baseline_rmse, units)} for the baseline.`,
        ...missLine,
      ],
    }
  }

  if (scope === 'counterfactual') {
    const block = blocks.sensitivity ?? null
    const features = payloadOf<SensitivityPayload>(block)?.features ?? []
    if (!block) return { title, headline: 'Input sensitivity was not computed for this explanation.', unavailable: NOT_COMPUTED('Input sensitivity') }
    if (features.length === 0) {
      return {
        title,
        headline: 'This run used no covariates, so there is no input to vary.',
        unavailable: { title: 'No inputs to vary', description: 'Add weather or calendar covariates to the forecast task to see how the target responds to them.' },
      }
    }
    const top = features[0]
    return {
      title,
      headline: `When ${humanize(top.feature)} was one standard deviation higher (+${num(top.std)}), the observed target was ${formatQuantity(Math.abs(top.effect_per_std), block.units)} ${top.effect_per_std >= 0 ? 'higher' : 'lower'} on average.`,
      stats: features.slice(0, 3).map(f => ({
        label: humanize(f.feature),
        value: `${f.effect_per_std >= 0 ? '+' : '−'}${num(Math.abs(f.effect_per_std))}`,
        unit: block.units,
        sublabel: `per +1 std dev (${num(f.std)})`,
      })),
      figure: { title: 'Target response per +1 std dev of each input', units: block.units, node: <SensitivityChart features={features} units={block.units} /> },
      takeaways: [
        'This is the observed response over the validation window (least-squares slope), not a re-run of the model with changed inputs.',
        'Inputs move together (e.g. radiation and sunshine), so their effects overlap — do not add them up.',
      ],
    }
  }

  if (scope === 'reliability') {
    if (!residualsBlock || summary?.mae == null) return noResiduals
    const unc = payloadOf<UncertaintyPayload>(blocks.uncertainty)?.summary
    const hours = (res?.by_hour ?? []).filter(h => h.mae > 0)
    const ranked = [...hours].sort((a, b) => b.mae - a.mae)
    const worst = ranked.slice(0, 3)
    const threshold = highErrorThreshold(summary.mae)
    const splits = cohortAvailability(series, summary.mae)
      .filter(c => (c.id === 'weekday' || c.id === 'weekend') && c.unavailable == null)
      .map(c => `${c.label} ${formatQuantity(errorStats(series.filter(p => matchesCohort(p, c.id, threshold))).mae, units)}`)
    const coverage = unc?.coverage_p10_p90
    const calibrated = coverage != null && Math.abs(coverage - 0.8) <= 0.05
    return {
      title,
      headline: worst.length > 0
        ? `The forecast is least reliable around ${worst.map(h => pad(h.hour)).join(', ')}, where the average miss reaches ${formatQuantity(worst[0].mae, units)} against ${formatQuantity(summary.mae, units)} overall.`
        : `The average miss is ${formatQuantity(summary.mae, units)} (MAE); no per-hour breakdown was recorded.`,
      stats: [
        { label: 'Worst hour', value: worst[0] ? pad(worst[0].hour) : '—', sublabel: worst[0] ? `MAE ${formatQuantity(worst[0].mae, units)}` : undefined, tone: 'warning' },
        {
          label: 'P10–P90 coverage',
          value: coverage != null ? `${Math.round(coverage * 100)}%` : '—',
          sublabel: 'Nominal 80%',
          tone: coverage == null ? 'default' : calibrated ? 'success' : 'warning',
        },
        { label: 'Band width', value: num(unc?.mean_interval_width), unit: unc?.mean_interval_width != null ? units : undefined, sublabel: 'Mean P90 − P10' },
      ],
      figure: hours.length > 0
        ? { title: 'Mean absolute error by hour of day', units, node: <HourlyErrorChart byHour={hours} overall={summary.mae} units={units} highlight={worst.map(h => h.hour)} /> }
        : undefined,
      takeaways: [
        coverage == null
          ? 'No prediction interval was recorded, so the forecast carries no uncertainty range.'
          : calibrated
            ? `The P10–P90 band holds ${Math.round(coverage * 100)}% of observed values — close to its nominal 80%, so it can be trusted as an uncertainty range.`
            : coverage > 0.8
              ? `The P10–P90 band holds ${Math.round(coverage * 100)}% of observed values — above its nominal 80%, so the band is wider than it needs to be.`
              : `The P10–P90 band holds only ${Math.round(coverage * 100)}% of observed values — below its nominal 80%, so real outcomes leave the band more often than stated.`,
        ...(ranked.length > 0 ? [`Plan extra margin in the highlighted hours; the best hour (${pad(ranked[ranked.length - 1].hour)}) misses by only ${formatQuantity(ranked[ranked.length - 1].mae, units)}.`] : []),
        ...(splits.length === 2 ? [`MAE by day type: ${splits.join(' · ')}.`] : []),
      ],
    }
  }

  // drivers
  const driverBlock = blocks.driver_ranking ?? null
  const driverPayload = payloadOf<DriverPayload>(driverBlock)
  const features = driverPayload?.features ?? []
  if (!driverBlock) return { title, headline: 'Driver evidence was not computed for this run.', unavailable: NOT_COMPUTED('Driver ranking') }
  if (features.length === 0) {
    return {
      title,
      headline: 'This run used no covariates, so no input can be ranked as a driver — the model only saw the target’s own history.',
      unavailable: { title: 'No inputs to rank', description: 'Add weather or calendar covariates to the forecast task to see which inputs drive the target.' },
    }
  }
  const [first, second] = features
  const strong = features.filter(f => Math.abs(f.importance) >= 0.5).length
  const top = features.slice(0, 3)
  const heat = payloadOf<{ features?: string[]; hours?: number[]; matrix?: number[][] }>(blocks.feature_time_attribution)
  const hourlyRows = top.map(f => heat?.matrix?.[heat.features?.indexOf(f.feature) ?? -1]).filter((r): r is number[] => r != null)
  const hours = heat?.hours ?? Array.from({ length: 24 }, (_, i) => i)
  const peakHours = hourlyRows[0]
    ? hourlyRows[0].map((v, i) => ({ hour: hours[i] ?? i, v })).sort((a, b) => b.v - a.v).slice(0, 3).map(h => pad(h.hour)).sort()
    : []
  const rest = features.slice(3)
  return {
    title,
    headline: `${humanize(first.feature)} is the input most associated with the target (|r| ${first.importance.toFixed(2)})${second ? `, followed by ${humanize(second.feature)} (${second.importance.toFixed(2)})` : ''}.`,
    stats: top.map((f, i) => ({ label: humanize(f.feature), value: f.importance.toFixed(2), unit: '|r|', sublabel: `#${i + 1} of ${features.length} inputs`, tone: i === 0 ? 'brand' : 'default' })),
    figure:
      hourlyRows.length === top.length
        ? { title: 'Association by hour of day — top inputs', units: '|r|', node: <DriverHourlyChart features={top.map(f => f.feature)} hours={hours} rows={hourlyRows} /> }
        : {
            title: 'Driver ranking',
            units: driverBlock.units,
            node: <BarList data={features.map((f, i) => ({ name: humanize(f.feature), value: Math.abs(f.importance), highlighted: i === 0 }))} max={1} valueFormatter={v => v.toFixed(3)} />,
          },
    takeaways: [
      `${strong} of ${features.length} inputs have a strong association (|r| ≥ 0.5)${rest.length > 0 ? `; the others are ${rest.map(f => `${humanize(f.feature)} (${f.importance.toFixed(2)})`).join(', ')}` : ''}.`,
      ...(peakHours.length > 0 ? [`${humanize(first.feature)} matters most around ${peakHours.join(', ')}.`] : []),
      'Association shows what moves together with the target, not proof that the input causes it.',
    ],
  }
}

/* ── Optimisation ─────────────────────────────────────────────────────────── */

const CONSTRAINT_LEGEND = (
  <Legend
    items={[
      { label: 'Binding (0 slack)', color: 'var(--danger-solid)' },
      { label: 'Active', color: 'var(--warning-solid)' },
      { label: 'Headroom', color: 'var(--success-solid)' },
    ]}
  />
)

function GuidedOptimisation({ scope, blocks, loading, experimentId }: {
  scope: string
  blocks: Blocks
  loading: boolean
  experimentId: number
}) {
  const dispatchData = useDispatch(experimentId)
  const objective = blocks.objective_decomposition ?? null
  const objPayload = payloadOf<ObjectivePayload>(objective)
  const constraintRows = payloadOf<{ constraints?: ConstraintRow[] }>(blocks.constraint_activity)?.constraints ?? []
  const provenance = (objective?.provenance ?? {}) as { status_name?: string; mip_gap?: number }
  const totalCost = objPayload?.total ?? 0
  const terms = Object.entries(objPayload?.components ?? {}).map(([name, value]) => ({ name, value, share: Math.abs(value) / (Math.abs(totalCost) || 1) }))
  const bindingRows = constraintRows.filter(c => c.status === 'binding')

  // Objective and constraint evidence are independent, and each must be nonempty to count: runs
  // that recorded no solver evidence return explicit empty blocks ({components: {}, total: 0}).
  const hasObjective = objPayload != null && (terms.length > 0 || totalCost !== 0)
  const hasConstraints = constraintRows.length > 0
  const topTerm = [...terms].sort((a, b) => Math.abs(b.value) - Math.abs(a.value))[0]
  const topBinding = bindingRows[0]
  const notRecorded = {
    title: 'Solver evidence not recorded',
    description: "Runs record solver evidence only when the optimiser reports its objective terms and constraint slacks; this run's results do not include them.",
  }
  const dispatchFigure = dispatchData != null && dispatchData.length > 0 ? <DispatchChart data={dispatchData} height={260} /> : null

  const answer: Answer = (() => {
    if (scope === 'baseline') {
      const title = 'Which constraints are limiting the schedule?'
      if (!hasConstraints) return { title, headline: 'No constraint activity was recorded for this run: its results carry no solver constraint slacks.', unavailable: notRecorded }
      return {
        title,
        headline: bindingRows.length > 0
          ? `${bindingRows.length} of ${constraintRows.length} constraints are binding (zero slack). Tightest: ${humanize(topBinding.name)} — the schedule sits exactly on this limit.`
          : `All ${constraintRows.length} constraints have positive slack — the schedule operates strictly inside every limit.`,
        stats: [
          { label: 'Binding constraints', value: String(bindingRows.length), sublabel: `of ${constraintRows.length} tracked`, tone: bindingRows.length > 0 ? 'danger' : 'success' },
          { label: 'Top constraint', value: topBinding ? humanize(topBinding.name) : 'None' },
          { label: 'Tightest slack', value: bindingRows.length > 0 ? `${Math.min(...bindingRows.map(c => c.slack)).toFixed(3)} kWh` : '—' },
        ],
        figure: {
          title: 'Slack per constraint',
          units: 'kWh',
          legend: CONSTRAINT_LEGEND,
          node: <ConstraintSlackChart rows={[...bindingRows, ...constraintRows.filter(c => c.status !== 'binding')]} />,
        },
        takeaways: bindingRows.length > 0
          ? [
              `Binding limits are hard walls: pushing harder on "${humanize(topBinding.name)}" changes the schedule, not the outcome, until the limit itself is relaxed.`,
              'Non-binding limits have room left — small input changes there cost nothing.',
            ]
          : ['Nothing is limiting the schedule. The optimiser had full freedom within all recorded limits.'],
      }
    }
    if (scope === 'counterfactual') {
      const title = 'How close is this solution to the optimum?'
      if (provenance.status_name == null) return { title, headline: 'The solver status was not recorded for this run.', unavailable: notRecorded }
      return {
        title,
        headline: provenance.mip_gap != null
          ? `The solver reports status ${provenance.status_name} with a MIP gap of ${provenance.mip_gap.toExponential(2)} — no feasible schedule is more than ${(provenance.mip_gap * 100).toFixed(2)}% cheaper.`
          : `The solver reports status ${provenance.status_name}; no MIP gap was recorded.`,
        stats: [
          { label: 'Solver status', value: provenance.status_name, tone: 'brand' },
          { label: 'MIP gap', value: provenance.mip_gap != null ? provenance.mip_gap.toExponential(2) : '—', sublabel: provenance.mip_gap != null ? `${(provenance.mip_gap * 100).toFixed(2)}% from proven optimum` : undefined },
          { label: 'Constraints tracked', value: hasConstraints ? String(constraintRows.length) : '—', sublabel: hasConstraints ? `${bindingRows.length} binding` : undefined },
        ],
        figure: dispatchFigure ? { title: 'Dispatch schedule (24 h)', node: dispatchFigure } : undefined,
        takeaways: [
          provenance.mip_gap != null && provenance.mip_gap <= 1e-4
            ? 'A MIP gap of (near) zero means the solver proved this schedule optimal for these inputs.'
            : 'A non-zero MIP gap bounds how much cheaper a better schedule could be.',
          'The binding limits (see "Which limits bind?") are the ones to relax for a cheaper outcome.',
        ],
      }
    }
    if (scope === 'reliability') {
      const title = 'Where are the flexibility bottlenecks?'
      if (!hasConstraints) return { title, headline: 'No constraint activity was recorded for this run: its results carry no solver constraint slacks.', unavailable: notRecorded }
      const bySlack = [...constraintRows].sort((a, b) => b.slack - a.slack)
      return {
        title,
        headline: bindingRows.length > 0
          ? `${bindingRows.length} storage or grid limit(s) are binding — those assets are fully committed and cannot absorb additional flexibility. ${constraintRows.length - bindingRows.length} limit(s) still have headroom.`
          : 'Every constraint has positive slack — all assets retain flexibility headroom; no bottleneck is active.',
        stats: [
          { label: 'Binding limits', value: String(bindingRows.length), tone: bindingRows.length > 0 ? 'danger' : 'success' },
          { label: 'Headroom limits', value: String(constraintRows.length - bindingRows.length), tone: 'success' },
          { label: 'Largest slack', value: `${bySlack[0].slack.toFixed(1)} kWh`, sublabel: humanize(bySlack[0].name) },
        ],
        figure: { title: 'Headroom per limit, most first', units: 'kWh', legend: CONSTRAINT_LEGEND, node: <ConstraintSlackChart rows={bySlack} /> },
        takeaways: bindingRows.length > 0
          ? [
              'A binding storage or grid limit means that asset is saturated — extra flexibility offers from it would be rejected.',
              'Assets behind non-binding limits can still shift energy; those are your dispatchable resources.',
            ]
          : ['All assets retain headroom — the portfolio can absorb more flexibility than this run asked for.'],
      }
    }
    const title = 'What drives the total cost?'
    if (!hasObjective) return { title, headline: 'No solver objective evidence was recorded for this run: its results carry no per-term objective, so the cost cannot be decomposed.', unavailable: notRecorded }
    const reconciled = objPayload?.recomputed_total == null
      ? 'The per-term sum was not recorded, so the breakdown cannot be checked against the solver total.'
      : Math.abs(objPayload.recomputed_total - totalCost) > Math.max(0.01, Math.abs(totalCost) * 0.001)
        ? `The terms sum to €${objPayload.recomputed_total.toFixed(2)}, not the solver total €${totalCost.toFixed(2)} — treat the breakdown as approximate.`
        : 'The terms sum to the solver total, so the decomposition is complete.'
    return {
      title,
      headline: topTerm
        ? `${humanize(topTerm.name)} contributes the largest share of the solver objective at €${topTerm.value.toFixed(2)} (${(topTerm.share * 100).toFixed(0)}% of €${totalCost.toFixed(2)}).`
        : `The solver objective totals €${totalCost.toFixed(2)} with no per-term breakdown recorded.`,
      stats: [
        { label: 'Solver objective', value: `€${totalCost.toFixed(2)}`, tone: 'brand' },
        { label: 'Top driver', value: topTerm ? humanize(topTerm.name) : '—' },
        { label: 'Driver share', value: topTerm ? `${(topTerm.share * 100).toFixed(0)}%` : '—', sublabel: topTerm ? `€${topTerm.value.toFixed(2)}` : undefined },
      ],
      figure: terms.length > 0 ? { title: 'Objective by cost term', units: 'EUR', node: <ObjectiveChart terms={terms} /> } : undefined,
      takeaways: [...(topTerm ? [`Cost reduction should start with "${humanize(topTerm.name)}" — it is the largest share of the objective.`] : []), reconciled],
    }
  })()

  return (
    <AnswerCard label="Guided optimisation explanation" answer={loading ? null : answer} fallbackTitle={answer.title}>
      {dispatchData === null && <Alert variant="danger" description={DISPATCH_FAILED} />}
      {!loading && dispatchFigure && !(scope === 'counterfactual' && answer.figure) && (
        <CollapsibleEvidence title="Dispatch schedule (24 h)" hint="Demand, PV, grid and battery series behind this answer">
          {dispatchFigure}
        </CollapsibleEvidence>
      )}
    </AnswerCard>
  )
}

/* ── Building blocks ──────────────────────────────────────────────────────── */

function AnswerCard({ label, subtitle, answer, fallbackTitle, children }: {
  label: string
  subtitle?: string
  /** `null` while the evidence loads. */
  answer: Answer | null
  fallbackTitle: string
  children?: ReactNode
}) {
  return (
    <Card className="overflow-hidden" role="region" aria-label={label}>
      <div className="flex flex-col gap-1 px-5 py-4">
        <Text variant="heading" weight="semibold" tone="default">{answer?.title ?? fallbackTitle}</Text>
        {subtitle && <Text as="p" mono size="xs" tone="muted">{subtitle}</Text>}
        <Text as="p" size="sm" tone="soft" leading="relaxed" className="mt-1 max-w-4xl">
          {answer?.headline ?? 'Reading the evidence…'}
        </Text>
      </div>

      {answer == null ? (
        <div className="border-t border-(--border-subtle) px-5 py-4">
          <Skeleton className="h-64 w-full" />
        </div>
      ) : answer.unavailable ? (
        <div className="border-t border-(--border-subtle) px-5 py-4">
          <EmptyState variant="dashed" size="compact" title={answer.unavailable.title} description={answer.unavailable.description} className="py-6" />
        </div>
      ) : (
        <>
          {answer.stats && answer.stats.length > 0 && (
            <div
              className="grid grid-cols-1 divide-y divide-(--border-subtle) border-t border-(--border-subtle) sm:grid-cols-3 sm:divide-x sm:divide-y-0"
              aria-label="Key numbers"
            >
              {answer.stats.map(s => (
                <KeyStat key={s.label} {...s} />
              ))}
            </div>
          )}
          {answer.figure && (
            <section className="flex flex-col gap-3 border-t border-(--border-subtle) px-5 py-4" aria-label={answer.figure.title}>
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
                <Text variant="eyebrow" tone="muted">{answer.figure.title}</Text>
                {answer.figure.legend ?? (answer.figure.units && <Text variant="eyebrow" size="xs" tone="muted">{answer.figure.units}</Text>)}
              </div>
              {answer.figure.node}
            </section>
          )}
          {answer.takeaways && answer.takeaways.length > 0 && (
            <section className="border-t border-(--border-subtle) px-5 py-4" aria-label="What this means">
              <Text variant="eyebrow" tone="muted">What this means</Text>
              <Stack as="ul" gap={1.5} className="mt-2">
                {answer.takeaways.map((line, i) => (
                  <Text as="li" key={i} size="sm" tone="default" leading="relaxed">· {line}</Text>
                ))}
              </Stack>
            </section>
          )}
        </>
      )}
      {children}
    </Card>
  )
}

type StatTone = 'default' | 'brand' | 'success' | 'warning' | 'danger'

interface KeyStatProps {
  label: string
  value: string
  unit?: string
  sublabel?: string
  tone?: StatTone
}

/** Tone is a small square before the label; the figure itself stays in ink. */
const STAT_MARK: Record<StatTone, string> = {
  default: '',
  brand: 'bg-(--interactive-primary-bg)',
  success: 'bg-(--success-foreground)',
  warning: 'bg-(--warning-foreground)',
  danger: 'bg-(--danger-foreground)',
}

function KeyStat({ label, value, unit, sublabel, tone = 'default' }: KeyStatProps) {
  return (
    <div className="flex min-w-0 flex-col gap-1 px-5 py-4">
      <span className="flex min-w-0 items-center gap-2">
        {tone !== 'default' && <span className={cn('size-2 shrink-0 rounded-[2px]', STAT_MARK[tone])} aria-hidden="true" />}
        <Text variant="eyebrow" size="xs" tone="muted" truncate>{label}</Text>
      </span>
      <div className="flex min-w-0 items-baseline gap-1.5">
        <Text as="p" mono weight="semibold" tone="default" truncate title={value} className="text-xl leading-snug">{value}</Text>
        {unit && <Text as="span" mono size="xs" tone="muted" className="shrink-0">{unit}</Text>}
      </div>
      {sublabel && <Text size="xs" tone="muted" truncate>{sublabel}</Text>}
    </div>
  )
}

function CollapsibleEvidence({ title, hint, children }: { title: string; hint: string; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <section className="border-t border-(--border-subtle)">
      <Button
        type="button"
        variant="ghost"
        size="sm"
        onClick={() => setOpen(o => !o)}
        aria-expanded={open}
        className="flex h-auto w-full items-center justify-between gap-3 rounded-none px-5 py-3.5 text-left focus-visible:ring-inset"
      >
        <div className="min-w-0 text-left">
          <Text variant="eyebrow" tone="muted" className="block">{title}</Text>
          <Text size="xs" tone="muted" className="mt-0.5 block truncate">{hint}</Text>
        </div>
        <ChevronDown className={cn('size-4 shrink-0 text-(--text-soft) transition-transform', open && 'rotate-180')} aria-hidden="true" />
      </Button>
      <Collapse open={open} lazy innerClassName="px-5 pb-4">
        {children}
      </Collapse>
    </section>
  )
}
