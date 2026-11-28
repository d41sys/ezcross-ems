import { z } from 'zod'
import { StructuredInputCards } from '../../structured-input-cards'
import { GenericBody } from '../generic'
import { envelopeData } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import type { ToolRenderProps, ToolRenderer } from '../types'
import { InputCardSchema } from './schemas'

const DataSchema = z.object({ cards: z.array(InputCardSchema) })

function CollectInputsSummary({ result, isError }: ToolRenderProps) {
  if (!result || isError) return null
  const data = DataSchema.safeParse(envelopeData(result))
  if (!data.success) return <InvalidArg what="result" inline />
  const confirmed = data.data.cards.filter(card => card.status === 'confirmed').length
  return (
    <SummaryText>
      {confirmed}/{data.data.cards.length} confirmed
    </SummaryText>
  )
}

/** Read-only history copy: values render as text (the pinned cards are the control). */
function CollectInputsBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />
  const data = DataSchema.safeParse(envelopeData(props.result))
  if (!data.success) return <InvalidArg what="result" />
  return <StructuredInputCards cards={data.data.cards} />
}

export const collectInputsRenderer: ToolRenderer = { Summary: CollectInputsSummary, Body: CollectInputsBody }
