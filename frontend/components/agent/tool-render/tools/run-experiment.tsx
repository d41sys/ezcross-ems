import { z } from 'zod'
import { Button } from '@/components/ui'
import { RunProgressCard } from '../../run-progress-card'
import { GenericBody } from '../generic'
import { envelopeData } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import type { ToolRenderProps, ToolRenderer } from '../types'
import { RunSchema } from './schemas'

/** Mirrors `run_experiment.input_schema` (backend/app/services/agent/tool_registry.py). */
const ArgsSchema = z.object({
  service: z.string(),
  algorithm_ids: z.array(z.string()),
  kpi_ids: z.array(z.string()).optional(),
  engine_id: z.string().optional(),
  environment_id: z.number().nullable().optional(),
})

const DataSchema = z.object({ run: RunSchema })

function RunExperimentSummary({ args, result }: ToolRenderProps) {
  const parsed = ArgsSchema.safeParse(args)
  if (!parsed.success) return <InvalidArg inline />
  const run = result ? DataSchema.safeParse(envelopeData(result)) : null
  return (
    <SummaryText>
      {parsed.data.service} · algos[{parsed.data.algorithm_ids.length}]
      {run?.success && ` · run #${run.data.run.id}`}
    </SummaryText>
  )
}

function RunExperimentBody(props: ToolRenderProps) {
  const args = ArgsSchema.safeParse(props.args)
  const data = DataSchema.safeParse(envelopeData(props.result))
  const openRun = props.host?.openRun
  return (
    <>
      {!args.success && <InvalidArg />}
      {props.result && !props.isError && !data.success && <InvalidArg what="result" />}
      {data.success && (
        <div className="flex items-center gap-2">
          <div className="min-w-0 flex-1">
            <RunProgressCard run={data.data.run} />
          </div>
          {openRun && (
            <Button type="button" variant="ghost" size="sm" onClick={() => openRun(data.data.run.id)}>
              Open run
            </Button>
          )}
        </div>
      )}
      <GenericBody {...props} />
    </>
  )
}

export const runExperimentRenderer: ToolRenderer = { Summary: RunExperimentSummary, Body: RunExperimentBody }
