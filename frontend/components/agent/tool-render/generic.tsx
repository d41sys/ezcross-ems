// Adapted from oh-my-pi collab-web packages/collab-web/src/tool-render/generic.tsx (MIT, © Mario Zechner / Stencil Labs)
import { z } from 'zod'
import { CodeBlock, Text, type CodeBlockTab } from '@/components/ui'
import { TOOL_OUTCOMES, resultText, safeStringify } from './outcome'
import { SummaryText, summariseArgs } from './parts'
import type { ToolRenderProps, ToolRenderer } from './types'

/**
 * Whitelist for untrusted `result.details`: only these fields, with these types,
 * reach the generic body; anything else the payload carries is dropped.
 */
const GenericDetailsSchema = z.object({
  result: z.unknown().optional(),
  error: z.string().optional(),
  error_code: z.string().optional(),
  outcome: z.enum(TOOL_OUTCOMES).optional(),
  data: z.unknown().optional(),
  units: z.record(z.string(), z.string()).optional(),
  hint: z.string().optional(),
})

export type GenericDetails = z.infer<typeof GenericDetailsSchema>

export function parseGenericDetails(details: unknown): GenericDetails {
  const parsed = GenericDetailsSchema.safeParse(details)
  return parsed.success ? parsed.data : {}
}

function GenericSummary({ args }: ToolRenderProps) {
  return <SummaryText>{summariseArgs(args)}</SummaryText>
}

/** Args / Result tabs (4 kB cap each), user-safe error and hint. */
export function GenericBody({ args, result, isError }: ToolRenderProps) {
  const details = parseGenericDetails(result?.details)
  const output = details.result ?? details.data ?? (resultText(result) || undefined)

  const tabs: CodeBlockTab[] = []
  if (Object.keys(args).length > 0) tabs.push({ label: 'Args', code: safeStringify(args), language: 'json' })
  if (!isError && output !== undefined) {
    const shown = details.units ? { value: output, units: details.units } : output
    tabs.push({ label: 'Result', code: safeStringify(shown), language: typeof shown === 'string' ? undefined : 'json' })
  }

  return (
    <>
      {isError && (
        <Text variant="caption" tone="danger" leading="relaxed">
          {details.error || resultText(result) || 'Tool execution failed'}
          {details.error_code && (
            <Text as="span" size="xs" mono tone="muted">
              {' · '}
              {details.error_code}
            </Text>
          )}
        </Text>
      )}
      {details.hint && (
        <Text variant="caption" tone="soft" leading="relaxed">
          {details.hint}
        </Text>
      )}
      {tabs.length > 0 && <CodeBlock tabs={tabs} bodyClassName="max-h-48 overflow-auto px-3 py-2 text-xs leading-relaxed" />}
    </>
  )
}

export const genericRenderer: ToolRenderer = { Summary: GenericSummary, Body: GenericBody }
