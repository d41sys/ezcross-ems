import { z } from 'zod'
import { PlanReviewCard } from '../../plan-review-card'
import { GenericBody } from '../generic'
import { envelopeData } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import type { ToolRenderProps, ToolRenderer } from '../types'
import { InputCardSchema, PlanSchema } from './schemas'

const DataSchema = z.object({ plan: PlanSchema, cards: z.array(InputCardSchema).default([]) })

function PlanProposeSummary({ result, isError }: ToolRenderProps) {
  if (!result || isError) return null
  const data = DataSchema.safeParse(envelopeData(result))
  if (!data.success) return <InvalidArg what="result" inline />
  return (
    <SummaryText>
      v{data.data.plan.version} · {data.data.plan.content_hash.slice(0, 7)}
    </SummaryText>
  )
}

/** Read-only history copy: no approve action (the pinned card is the control). */
function PlanProposeBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />
  const data = DataSchema.safeParse(envelopeData(props.result))
  if (!data.success) return <InvalidArg what="result" />
  return <PlanReviewCard plan={data.data.plan} cards={data.data.cards} />
}

export const planProposeRenderer: ToolRenderer = { Summary: PlanProposeSummary, Body: PlanProposeBody }
