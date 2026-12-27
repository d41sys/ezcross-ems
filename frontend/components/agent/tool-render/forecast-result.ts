import { z } from 'zod'
import type { ToolCallContent, ToolResultMessage } from '@/lib/agent/frames'

/**
 * Finished forecast runs among tool results. Every number is the tool's own: `forecast_pipeline` returns
 * one run, `get_runs` the latest runs of a task, newest first.
 */

const Num = z.number().finite()

const RunSchema = z.object({
  experiment_id: z.number().int(),
  status: z.literal('completed'),
  model_used: z.string().optional(),
  verdict: z.enum(['better', 'worse', 'not_significant', 'no_baseline']).optional(),
  model_mae: Num.optional(),
  metrics: z.record(z.string(), z.unknown()).nullish(),
  mae_delta_pct: Num.optional(),
  horizon_hours: Num.nullish(),
  scored_rows: Num.optional(),
})

const DetailsSchema = z.object({
  outcome: z.enum(['ok', 'not_better_than_baseline']),
  data: z.union([RunSchema, z.array(z.unknown()).transform(runs => runs[0]).pipe(RunSchema)]),
})

const ArgsSchema = z.object({ task_id: z.number().int() })

export interface ForecastResult {
  experimentId: number
  taskId: number
  model: string | null
  /** Mean absolute error of the model, on the rows the baseline is scored on where there is one. */
  mae: number
  /** Change of the error against the grid operator's nomination, in percent; negative is better. */
  deltaPct: number | null
  verdict: 'better' | 'worse' | 'not_significant' | 'no_baseline' | null
  horizonHours: number | null
  scoredRows: number | null
}

const SOURCES = new Set(['forecast_pipeline', 'get_runs'])

/** One entry per run, in the order the agent got them; a later result for the same run replaces the earlier one. */
export function forecastResults(
  calls: readonly ToolCallContent[],
  results: ReadonlyMap<string, ToolResultMessage>,
): ForecastResult[] {
  const found = new Map<number, ForecastResult>()
  for (const call of calls) {
    const result = SOURCES.has(call.name) ? results.get(call.id) : undefined
    if (!result || result.isError) continue
    const args = ArgsSchema.safeParse(call.arguments)
    const details = DetailsSchema.safeParse(result.details)
    if (!args.success || !details.success) continue
    const run = details.data.data
    const mae = run.model_mae ?? run.metrics?.mae
    if (typeof mae !== 'number') continue
    found.set(run.experiment_id, {
      experimentId: run.experiment_id,
      taskId: args.data.task_id,
      model: run.model_used ?? null,
      mae,
      deltaPct: run.mae_delta_pct ?? null,
      verdict: run.verdict ?? null,
      horizonHours: run.horizon_hours ?? null,
      scoredRows: run.scored_rows ?? null,
    })
  }
  return [...found.values()]
}
