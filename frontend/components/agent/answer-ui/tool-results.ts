'use client'

import { createContext, useContext, useMemo } from 'react'
import { z } from 'zod'
import type { ToolResultMessage } from '@/lib/agent/frames'

/** Tool results of the thread, by call id. Interface in an answer takes its data from here, not from the model. */
export const ToolResultsContext = createContext<ReadonlyMap<string, ToolResultMessage>>(new Map())

const Num = z.number().finite()

/** What `get_experiment` returns of a dispatch (harness `experiment-tools.ts`). */
const DispatchDetailsSchema = z.object({
  outcome: z.literal('ok'),
  data: z.object({
    experiment_id: z.number().int(),
    name: z.string(),
    dispatch: z.object({
      peak_import_kw: Num,
      peak_import_at: z.string(),
      period_minutes: Num,
      periods: z
        .array(
          z.object({
            from: z.string(),
            grid_import_kw: Num,
            grid_export_kw: Num,
            demand_kw: Num.optional(),
            pv_kw: Num.optional(),
            battery_charge_kw: Num.optional(),
            battery_discharge_kw: Num.optional(),
          }),
        )
        .min(2),
    }),
  }),
})

export type ExperimentDispatch = z.infer<typeof DispatchDetailsSchema>['data']

/** The dispatch of a run the agent has read in this thread; `null` when it has not. */
export function findExperimentDispatch(
  results: ReadonlyMap<string, ToolResultMessage>,
  experimentId: number,
): ExperimentDispatch | null {
  for (const result of [...results.values()].reverse()) {
    if (result.toolName !== 'get_experiment' || result.isError) continue
    const details = DispatchDetailsSchema.safeParse(result.details)
    if (details.success && details.data.data.experiment_id === experimentId) return details.data.data
  }
  return null
}

export function useExperimentDispatch(experimentId: number): ExperimentDispatch | null {
  const results = useContext(ToolResultsContext)
  return useMemo(() => findExperimentDispatch(results, experimentId), [results, experimentId])
}
