import { z } from 'zod'
import { FileDiffCard } from '../../file-diff-card'
import { GenericBody } from '../generic'
import { envelopeData } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import type { ToolRenderProps, ToolRenderer } from '../types'

export const DiffDetailsSchema = z.object({
  diff: z.string(),
  additions: z.number().int().nonnegative().optional(),
  deletions: z.number().int().nonnegative().optional(),
  path: z.string().optional(),
})

function DiffSummary({ result, isError }: ToolRenderProps) {
  if (!result || isError) return null
  const data = DiffDetailsSchema.safeParse(envelopeData(result))
  if (!data.success) return <InvalidArg what="result" inline />
  return (
    <SummaryText>
      +{data.data.additions ?? 0} −{data.data.deletions ?? 0}
    </SummaryText>
  )
}

function DiffBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />
  const data = DiffDetailsSchema.safeParse(envelopeData(props.result))
  if (!data.success) return <InvalidArg what="result" />
  return (
    <FileDiffCard
      filePath={data.data.path ?? 'plan'}
      additions={data.data.additions}
      deletions={data.data.deletions}
      diff={data.data.diff}
      defaultExpanded
    />
  )
}

/** `plan_diff`, and any tool whose details carry a `diff`. */
export const diffRenderer: ToolRenderer = { Summary: DiffSummary, Body: DiffBody }
