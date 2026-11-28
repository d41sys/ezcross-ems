import type { ExplanationBlock } from '@/types/explanation-artifact'
import {
  type ConstraintRow,
  type DriverPayload,
  type ObjectivePayload,
  type ResidualsPayload,
  type SensitivityPayload,
  type UncertaintyPayload,
  COHORTS,
  cohortAvailability,
  errorStats,
  formatQuantity,
  highErrorThreshold,
  humanize,
  matchesCohort,
  payloadOf,
} from './evidence'

export interface EvidenceAnswer {
  content: string
  /** Block ids the answer was read from. */
  citations: string[]
}

export interface EvidenceContext {
  workload: string | undefined
  blocks: Record<string, ExplanationBlock | null>
  /** Cohort selected in the rail (expert mode); scopes accuracy answers. */
  cohort?: string | null
}

export const FORECAST_PROMPTS = [
  'Which inputs drive the load most?',
  'How does it compare to the baseline?',
  'Which hours miss the most?',
  'How accurate is it on weekends?',
  'What if an input changes?',
  'How reliable is the P10–P90 band?',
]

export const OPTIMISATION_PROMPTS = [
  'Which cost terms dominate?',
  'Which constraints are binding?',
  'Is the solution optimal?',
  'Where is flexibility headroom left?',
]

const has = (q: string, pattern: RegExp) => pattern.test(q)

const COHORT_WORDS: Record<string, RegExp> = {
  weekday: /weekday|working day|business day/,
  weekend: /weekend|saturday|sunday/,
  summer: /summer/,
  winter: /winter/,
  high_error: /high.error|largest error/,
}

/**
 * Grounded Q&A over the computed explanation blocks: each question is routed by intent to the
 * block that holds the evidence and answered only with numbers read from it. Missing evidence is
 * stated as missing, and a question no block covers says so instead of guessing.
 */
export function answerQuestion(question: string, ctx: EvidenceContext): EvidenceAnswer {
  const q = question.toLowerCase()
  return ctx.workload === 'optimisation' ? answerOptimisation(q, ctx) : answerForecast(q, ctx)
}

function answerForecast(q: string, { blocks, cohort }: EvidenceContext): EvidenceAnswer {
  const residualsBlock = blocks.residuals ?? null
  const residuals = payloadOf<ResidualsPayload>(residualsBlock)
  const units = residualsBlock?.units ?? ''
  const series = residuals?.series ?? []
  const noResiduals: EvidenceAnswer = {
    content: 'No validation residuals were computed for this run, so accuracy questions cannot be answered. Press Recompute to compute them.',
    citations: [],
  }

  if (has(q, /baseline|naive|reference|benchmark|nominat|compare/)) {
    if (!residuals?.summary) return noResiduals
    const base = residuals.baseline
    if (!base) {
      return {
        content: `This dataset has no reference (baseline) forecast column, so the model cannot be compared against one. On its own the model misses by ${formatQuantity(residuals.summary.mae, units)} on an average step (MAE).`,
        citations: ['residuals'],
      }
    }
    const better = base.model_mae < base.baseline_mae
    return {
      content: `Over the ${base.rows} steps with a reference forecast, the model's MAE is ${formatQuantity(base.model_mae, units)} against ${formatQuantity(base.baseline_mae, units)} for the baseline — ${better ? `${Math.round((base.mae_skill ?? 0) * 100)}% lower error` : `${Math.round(-(base.mae_skill ?? 0) * 100)}% higher error, so the baseline is currently more accurate`}.`,
      citations: ['residuals'],
    }
  }

  if (has(q, /what if|what happens|sensitiv|\bif\b.*\b(rises?|increases?|drops?|decreases?|changes?|higher|lower)\b/)) {
    const block = blocks.sensitivity ?? null
    const features = payloadOf<SensitivityPayload>(block)?.features ?? []
    if (!block) {
      return { content: 'Input sensitivity has not been computed for this explanation yet. Press Recompute to compute it.', citations: [] }
    }
    if (features.length === 0) {
      return { content: 'This run used no covariates, so there is no input to vary.', citations: ['sensitivity'] }
    }
    const top = features
      .slice(0, 3)
      .map(f => `${humanize(f.feature)} ${f.effect_per_std >= 0 ? '+' : '−'}${formatQuantity(Math.abs(f.effect_per_std), block.units)}`)
      .join(', ')
    return {
      content: `When an input was one standard deviation higher, the observed target moved by: ${top}. This is the observed association over the validation window, not a re-run of the model.`,
      citations: ['sensitivity'],
    }
  }

  if (has(q, /hour|when|time of day|worst|peak|ramp/)) {
    const byHour = [...(residuals?.by_hour ?? [])].filter(h => h.mae > 0).sort((a, b) => b.mae - a.mae)
    if (byHour.length === 0) return noResiduals
    const top = byHour.slice(0, 3).map(h => `${String(h.hour).padStart(2, '0')}:00 (${formatQuantity(h.mae, units)})`).join(', ')
    return {
      content: `The hours of day with the largest average miss are ${top}. The best hour is ${String(byHour[byHour.length - 1].hour).padStart(2, '0')}:00 at ${formatQuantity(byHour[byHour.length - 1].mae, units)}.`,
      citations: ['residuals'],
    }
  }

  const askedCohort = COHORTS.find(c => has(q, COHORT_WORDS[c.id]))
  const scopedCohort = askedCohort?.id ?? (has(q, /accura|error|mae|rmse|miss|residual/) ? cohort : null)
  if (scopedCohort) {
    if (series.length === 0) return noResiduals
    const availability = cohortAvailability(series, residuals?.summary?.mae).find(c => c.id === scopedCohort)
    if (!availability || availability.unavailable) {
      return { content: `${availability?.label ?? humanize(scopedCohort)}: ${availability?.unavailable ?? 'not available'}.`, citations: ['residuals'] }
    }
    const threshold = highErrorThreshold(residuals?.summary?.mae)
    const stats = errorStats(series.filter(p => matchesCohort(p, scopedCohort, threshold)))
    return {
      content: `${availability.label} (${stats.n} steps): MAE ${formatQuantity(stats.mae, units)}, RMSE ${formatQuantity(stats.rmse, units)}, against ${formatQuantity(residuals?.summary?.mae, units)} MAE over all hours.`,
      citations: ['residuals'],
    }
  }

  if (has(q, /driver|feature|covariate|input|weather|calendar|most|shap|influen/)) {
    const features = payloadOf<DriverPayload>(blocks.driver_ranking)?.features ?? []
    if (!blocks.driver_ranking) {
      return { content: 'No driver evidence was computed for this run. Press Recompute to compute it.', citations: [] }
    }
    if (features.length === 0) {
      return { content: 'This run used no covariates, so there are no input drivers to rank.', citations: ['driver_ranking'] }
    }
    const top = features.slice(0, 3).map(f => `${humanize(f.feature)} (${f.importance.toFixed(2)})`).join(', ')
    return {
      content: `The inputs most associated with the target over the validation window are ${top} — absolute Pearson correlation, which shows association, not causation.`,
      citations: ['driver_ranking'],
    }
  }

  if (has(q, /uncertain|confiden|band|coverage|interval|p10|p90|reliab/)) {
    const summary = payloadOf<UncertaintyPayload>(blocks.uncertainty)?.summary
    if (summary?.coverage_p10_p90 == null) {
      return { content: 'No prediction-interval evidence was computed for this run, so band reliability cannot be assessed.', citations: blocks.uncertainty ? ['uncertainty'] : [] }
    }
    const coverage = summary.coverage_p10_p90
    const verdict = Math.abs(coverage - 0.8) <= 0.05 ? 'close to the nominal 80%' : coverage > 0.8 ? 'above the nominal 80%, so the band is wider than it needs to be' : 'below the nominal 80%, so the band is too narrow'
    return {
      content: `The P10–P90 band contains ${Math.round(coverage * 100)}% of the observed values — ${verdict}. Its mean width is ${formatQuantity(summary.mean_interval_width, blocks.uncertainty?.units)}.`,
      citations: ['uncertainty'],
    }
  }

  if (has(q, /bias|over.?predict|under.?predict|systematic/)) {
    const meanError = residuals?.summary?.mean_error
    if (meanError == null) return noResiduals
    return {
      content: `The mean error is ${formatQuantity(meanError, units)}: the model ${meanError > 0 ? 'over' : 'under'}-predicts on average (MAE ${formatQuantity(residuals?.summary?.mae, units)}).`,
      citations: ['residuals'],
    }
  }

  if (has(q, /accura|error|mae|rmse|miss|residual|good|wrong/)) {
    const summary = residuals?.summary
    if (summary?.mae == null) return noResiduals
    return {
      content: `Validation MAE is ${formatQuantity(summary.mae, units)} and RMSE is ${formatQuantity(summary.rmse, units)}; the single largest miss was ${formatQuantity(summary.max_abs_error, units)}.`,
      citations: ['residuals'],
    }
  }

  return {
    content: 'None of the computed evidence covers that question. I can answer about input drivers, the baseline comparison, hourly or weekday/weekend accuracy, input sensitivity, bias and the P10–P90 band.',
    citations: [],
  }
}

function answerOptimisation(q: string, { blocks }: EvidenceContext): EvidenceAnswer {
  const objectiveBlock = blocks.objective_decomposition ?? null
  const objective = payloadOf<ObjectivePayload>(objectiveBlock)
  const components = Object.entries(objective?.components ?? {})
  const rows = payloadOf<{ constraints?: ConstraintRow[] }>(blocks.constraint_activity)?.constraints ?? []
  const provenance = (objectiveBlock?.provenance ?? {}) as { status_name?: string; mip_gap?: number }
  const noObjective: EvidenceAnswer = { content: 'No objective decomposition was recorded for this run.', citations: [] }
  const noConstraints: EvidenceAnswer = { content: 'No constraint activity was recorded for this run.', citations: [] }

  if (has(q, /optimal|gap|mip|solver|status|proven/)) {
    if (!objectiveBlock || provenance.status_name == null) return { content: 'The solver status was not recorded for this run.', citations: [] }
    return {
      content: `The solver returned ${provenance.status_name}${provenance.mip_gap != null ? ` with a MIP gap of ${(provenance.mip_gap * 100).toFixed(2)}% — no feasible schedule is more than that cheaper` : ''}.`,
      citations: ['objective_decomposition'],
    }
  }

  if (has(q, /reconcil|sum|breakdown|add up/)) {
    if (components.length === 0) return noObjective
    if (objective?.recomputed_total == null) {
      return { content: 'The per-term sum was not recorded for this run, so the breakdown cannot be checked against the solver objective. Press Recompute to record it.', citations: ['objective_decomposition'] }
    }
    const drift = Math.abs(objective.recomputed_total - (objective.total ?? 0))
    return {
      content: `The cost terms sum to €${objective.recomputed_total.toFixed(2)} against a solver objective of €${(objective.total ?? 0).toFixed(2)} (drift €${drift.toFixed(4)}).`,
      citations: ['objective_decomposition'],
    }
  }

  if (has(q, /constraint|limit|binding|slack|bottleneck|headroom|flexib/)) {
    if (rows.length === 0) return noConstraints
    const binding = rows.filter(r => r.status === 'binding')
    if (has(q, /headroom|flexib/)) {
      const roomy = [...rows].filter(r => r.status !== 'binding').sort((a, b) => b.slack - a.slack).slice(0, 3)
      return {
        content: roomy.length > 0
          ? `Most headroom is left on ${roomy.map(r => `${humanize(r.name)} (${formatQuantity(r.slack, blocks.constraint_activity?.units)})`).join(', ')}; ${binding.length} limit(s) are fully used.`
          : `All ${rows.length} limits are binding — no flexibility headroom is left.`,
        citations: ['constraint_activity'],
      }
    }
    return {
      content: binding.length === 0
        ? `None of the ${rows.length} constraints is binding — the schedule stays inside every limit.`
        : `${binding.length} of ${rows.length} constraints are binding (zero slack): ${binding.slice(0, 3).map(r => humanize(r.name)).join(', ')}.`,
      citations: ['constraint_activity'],
    }
  }

  if (has(q, /cost|objective|saving|term|eur|€|spend|driver|dominat|expens/)) {
    if (components.length === 0) return noObjective
    const top = [...components].sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 3)
    return {
      content: `The solver objective totals €${(objective?.total ?? 0).toFixed(2)}. The largest terms are ${top.map(([k, v]) => `${humanize(k)} (€${v.toFixed(2)})`).join(', ')}.`,
      citations: ['objective_decomposition'],
    }
  }

  return {
    content: 'None of the computed evidence covers that question. I can answer about cost terms, binding constraints, flexibility headroom, solver optimality and whether the breakdown reconciles.',
    citations: [],
  }
}
