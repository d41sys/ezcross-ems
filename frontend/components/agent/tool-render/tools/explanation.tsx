// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/tools/* (MIT, © Mario Zechner / Stencil Labs)
import { Badge, Text } from '@/components/ui'
import { AgentMarkdown } from '../../agent-markdown'
import { envelopeData, resultText } from '../outcome'
import { InvalidArg, SummaryText } from '../parts'
import { GenericBody } from '../generic'
import type { ToolRenderProps, ToolRenderer } from '../types'
import {
  ExplanationArgsSchema,
  ExplanationDataSchema,
  type EvidenceItem,
} from './schemas'

function ExplanationSummary({ args, result }: ToolRenderProps) {
  const parsedArgs = ExplanationArgsSchema.safeParse(args)
  if (!parsedArgs.success) return <InvalidArg inline />

  const rawData = result ? envelopeData(result) : null
  const parsedData = rawData ? ExplanationDataSchema.safeParse(rawData) : null

  const title =
    parsedData?.success && (parsedData.data.title || parsedData.data.artifact_title)
      ? parsedData.data.title ?? parsedData.data.artifact_title
      : parsedData?.success && parsedData.data.target
        ? `${parsedData.data.workload ? `${parsedData.data.workload}: ` : ''}${parsedData.data.target}`
        : parsedArgs.data.title ??
          (parsedArgs.data.artifact_id != null
            ? `Artifact #${parsedArgs.data.artifact_id}`
            : parsedArgs.data.block_id != null
              ? `Evidence #${parsedArgs.data.block_id}`
              : 'Explanation artifact')

  return <SummaryText>{title}</SummaryText>
}

function ExplanationBody(props: ToolRenderProps) {
  if (!props.result || props.isError) return <GenericBody {...props} />

  const argsParsed = ExplanationArgsSchema.safeParse(props.args)
  const rawData = envelopeData(props.result)
  const dataParsed = ExplanationDataSchema.safeParse(rawData)

  if (!argsParsed.success || !dataParsed.success) {
    return (
      <>
        {!argsParsed.success && <InvalidArg what="arguments" />}
        {!dataParsed.success && <InvalidArg what="result" />}
      </>
    )
  }

  const data = dataParsed.data
  const markdown =
    data.markdown ??
    data.explanation ??
    data.summary ??
    data.content ??
    resultText(props.result)

  const evidence: EvidenceItem[] =
    data.evidence ?? data.evidence_list ?? data.blocks ?? []

  return (
    <div className="flex flex-col gap-3">
      {markdown && (
        <AgentMarkdown text={markdown} className="text-xs leading-relaxed" />
      )}

      {evidence.length > 0 && (
        <div className="flex flex-col gap-1.5" data-slot="evidence-list">
          <Text as="h4" variant="eyebrow" tone="muted">
            Evidence ({evidence.length})
          </Text>
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {evidence.map((item, idx) => (
              <li
                key={item.block_id ?? item.id ?? idx}
                className="flex flex-col gap-1 rounded border border-(--border-subtle) bg-(--surface-subtle) p-2 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-(--text-default)">
                    {item.title ?? item.statement ?? item.block_id ?? `Item #${idx + 1}`}
                  </span>
                  <div className="flex items-center gap-1.5">
                    {(item.method || item.kind) && (
                      <Badge size="sm" variant="neutral">
                        {item.method ?? item.kind}
                      </Badge>
                    )}
                    {(item.importance != null || item.score != null) && (
                      <span className="font-mono text-xs text-(--text-soft)">
                        {item.importance != null
                          ? `imp: ${item.importance > 0 ? '+' : ''}${item.importance.toFixed(2)}`
                          : `score: ${(item.score ?? 0).toFixed(2)}`}
                        {item.units ? ` ${item.units}` : ''}
                      </span>
                    )}
                  </div>
                </div>
                {(item.description || item.text) && (
                  <p className="m-0 text-(--text-soft) leading-relaxed">
                    {item.description ?? item.text}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}

export const explanationRenderer: ToolRenderer = {
  Summary: ExplanationSummary,
  Body: ExplanationBody,
}
